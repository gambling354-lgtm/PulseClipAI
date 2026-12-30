"""Plan and render several independent short compilations from saved highlights."""
from __future__ import annotations
import json,math,os,tempfile
from dataclasses import asdict
from pathlib import Path
from . import compilation,core,catalog,jobs

RESERVE=.10

def priority(item):
    c=item.clip
    return max(1,min(100,c.score))+30*int(c.favorite)+15*int(c.rating==1)

def cost(item):
    return math.ceil((item.clip.end-item.clip.start)*100-1e-8)/100+RESERVE

def plan(items,budget=60,max_reels=10,order="hook"):
    """Exact non-overlap on candidates, then best-fit heuristic across reels.
    Whole clips only; no claiming a globally optimal bin packing.
    """
    if not math.isfinite(budget) or not 1<=budget<=600 or type(max_reels) is not int or not 1<=max_reels<=30 or order not in ("hook","chronological"):raise ValueError("Некорректные лимиты пакета")
    if len(items)>100:raise ValueError("Максимум 100 подходящих моментов")
    for x in items:
        c=x.clip
        if not math.isfinite(c.start) or not math.isfinite(c.end) or not 0<=c.start<c.end:raise ValueError("Некорректный клип")
    eligible=[i for i,x in enumerate(items) if cost(x)<=budget+1e-8]
    selected=[eligible[i] for i in compilation.plan([items[i] for i in eligible],0,"chronological")["selected"]]
    groups=[];loads=[];assignment={}
    for i in sorted(selected,key=lambda j:(-priority(items[j]),-cost(items[j]),j)):
        charge=cost(items[i])
        possible=[j for j,total in enumerate(loads) if total+charge<=budget+1e-8]
        if possible:j=min(possible,key=lambda j:(budget-loads[j]-charge,j))
        elif len(groups)<max_reels:
            j=len(groups);groups.append([]);loads.append(0.)
        else:continue
        groups[j].append(i);loads[j]+=charge;assignment[i]=j+1
    source_order={s:i for i,s in enumerate(dict.fromkeys(x.source for x in items))}
    for group in groups:
        group.sort(key=lambda i:(source_order[items[i].source],items[i].clip.start,i))
        if order=="hook":
            first=max(group,key=lambda i:(priority(items[i]),-items[i].clip.start,-i))
            group.remove(first);group.insert(0,first)
    decisions=[]
    selected_set=set(selected);eligible_set=set(eligible)
    for i,x in enumerate(items):
        reason="Включён" if i in assignment else "Длиннее бюджета с резервом" if i not in eligible_set else "Пересечение / менее полезный вариант" if i not in selected_set else "Лимит количества роликов"
        decisions.append({"index":i,"reel":assignment.get(i),"reason":reason})
    return {"budget":budget,"max_reels":max_reels,"order":order,"groups":groups,"durations":[round(sum(items[i].clip.end-items[i].clip.start for i in g),3) for g in groups],"decisions":decisions}

STATE=".pulseclip_pack_state.json"
MAX_STATE=32*1024*1024

def publish_json(folder,name,body):
    target=Path(folder)/name;tmp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=folder,delete=False) as f:
            tmp=Path(f.name);json.dump(body,f,ensure_ascii=False,indent=2,allow_nan=False);f.flush();os.fsync(f.fileno())
        tmp.replace(target)
    finally:
        if tmp:tmp.unlink(missing_ok=True)

def publish_manifest(folder,body):publish_json(folder,"reel_pack.json",body)

def checked_groups(items,recipe):
    groups=recipe["groups"];budget=recipe["budget"]
    if not groups or len(groups)>recipe["max_reels"]:raise ValueError("Нет роликов в пакете")
    if not math.isfinite(budget) or not 1<=budget<=600:raise ValueError("Некорректный бюджет")
    flat=[i for group in groups for i in group]
    if len(set(flat))!=len(flat) or any(type(i) is not int or not 0<=i<len(items) for i in flat):raise ValueError("Некорректный план")
    compilation.validate([items[i] for i in flat],0)
    for group in groups:
        if not group or sum(cost(items[i]) for i in group)>budget+1e-8:raise ValueError("Превышен бюджет ролика")
    return groups

def manifest(items,recipe):
    return {"schema":2,"kind":"reel-pack","budget":recipe["budget"],"reserve_per_clip":RESERVE,"status":"rendering","reels":[{"file":f"reel_{k+1:02}.mp4","status":"pending","parts":[{"source":Path(items[i].source).name,"start":items[i].clip.start,"end":items[i].clip.end,"score":items[i].clip.score} for i in group]} for k,group in enumerate(recipe["groups"])],"excluded":[{"source":Path(items[d["index"]].source).name,"start":items[d["index"]].clip.start,"end":items[d["index"]].clip.end,"reason":d["reason"]} for d in recipe["decisions"] if d["reel"] is None]}

def render(items,recipe,folder,layout="fit",nvenc=True,stop=None,progress=lambda p,s:None,log=lambda s:None,**opts):
    """Create new directory and private recovery state before any encoding."""
    groups=checked_groups(items,recipe)
    for group in groups:
        for i in group:core.check_cancel(stop);compilation.verify(items[i])
    folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=False)
    state={"schema":1,"items":[asdict(x) for x in items],"recipe":recipe,"layout":layout,"nvenc":bool(nvenc),"options":opts}
    # This file contains local absolute paths and clip captions. It is not
    # a shareable manifest and is never published externally by the app.
    publish_json(folder,STATE,state)
    body=manifest(items,recipe);publish_manifest(folder,body)
    return execute(items,recipe,folder,body,layout,nvenc,stop,progress,log,opts)

def load_json(path):
    with Path(path).open("rb") as f:raw=f.read(MAX_STATE+1)
    if len(raw)>MAX_STATE:raise ValueError("План пакета слишком большой")
    return json.loads(raw)

def resume(folder,stop=None,progress=lambda p,s:None,log=lambda s:None):
    """Resume pending reels; require a verified receipt for every completed file."""
    folder=Path(folder).resolve()
    state=load_json(folder/STATE);body=load_json(folder/"reel_pack.json")
    if state.get("schema")!=1 or body.get("schema")!=2:raise ValueError("Пакет старой версии или повреждён; восстановление недоступно")
    if not isinstance(state.get("items"),list) or not 1<=len(state["items"])<=100:raise ValueError("Некорректные клипы пакета")
    items=[]
    for row in state["items"]:
        item=dict(row);item["clip"]=core.Clip(**item["clip"]);item["identity"]=tuple(item["identity"])
        items.append(compilation.Item(**item))
    recipe=state["recipe"];groups=checked_groups(items,recipe);expected=manifest(items,recipe)
    if not isinstance(body.get("reels"),list) or len(body["reels"])!=len(groups) or body.get("budget")!=expected["budget"]:raise ValueError("Отчёт не соответствует плану")
    for j,(row,wanted) in enumerate(zip(body["reels"],expected["reels"])):
        core.check_cancel(stop)
        if row.get("file")!=wanted["file"] or row.get("parts")!=wanted["parts"] or row.get("status") not in ("done","pending"):raise ValueError("Отчёт не соответствует плану")
        path=folder/wanted["file"]
        if row["status"]=="done":
            size,sha=jobs.hash_file(path,stop)
            if row.get("receipt")!={"size":size,"sha256":sha}:raise ValueError("Готовый ролик изменён; восстановление остановлено: "+path.name)
        else:
            if path.exists():raise ValueError("Найден файл без подтверждения готовности; перенесите его перед повтором: "+path.name)
            for i in groups[j]:compilation.verify(items[i])
    opts=state["options"]
    if not isinstance(opts,dict):raise ValueError("Некорректные настройки пакета")
    body["status"]="rendering";publish_manifest(folder,body)
    return execute(items,recipe,folder,body,state["layout"],state["nvenc"],stop,progress,log,opts)

def execute(items,recipe,folder,body,layout,nvenc,stop,progress,log,opts):
    groups=recipe["groups"];budget=recipe["budget"]
    try:
        for j,group in enumerate(groups):
            core.check_cancel(stop)
            chosen=[items[i] for i in group];row=body["reels"][j]
            if row["status"]=="done":
                if row.get("encoder")=="libx264":nvenc=False
                catalog.register(folder/row["file"],[x.source for x in chosen],"compilation",row.get("encoder","recovered"),log=log)
                progress((j+1)/len(groups),f"Ролик {j+1}: проверенный готовый файл");continue
            cfg=dict(opts);cfg.pop("budget",None)
            result=compilation.render(chosen,folder/row["file"],layout,nvenc,stop,lambda p,s:progress((j+p)/len(groups),f"Ролик {j+1}/{len(groups)} • {s}"),log,budget=budget,**cfg)
            # Finish receipt even if cancellation arrives after final publication.
            size,sha=jobs.hash_file(result["path"])
            row.update(status="done",duration=round(result["duration"],3),encoder=result["encoder"],receipt={"size":size,"sha256":sha})
            if result["duration"]>budget+.001:row["warning"]="Длительность контейнера превысила бюджет (кадры / AAC)"
            if result["encoder"]=="libx264":nvenc=False
            publish_manifest(folder,body)
            catalog.register(result["path"],[x.source for x in chosen],"compilation",result["encoder"],log=log)
        body["status"]="done";publish_manifest(folder,body);progress(1,"Пакет роликов готов")
        return {"folder":str(folder),"manifest":body}
    except core.Cancelled:
        body["status"]="cancelled";publish_manifest(folder,body);log("Отменено; готовые ролики сохранены: "+str(folder));raise
    except Exception:
        body["status"]="failed"
        try:publish_manifest(folder,body)
        except OSError as exc:log("Не удалось обновить отчёт пакета: "+str(exc))
        log("Пакет прерван; готовые ролики сохранены: "+str(folder));raise
