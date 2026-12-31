"""Optional local AudioSet AST classifier. Acoustic labels, NOT emotion inference."""
import json,os,sys,math,tempfile,hashlib
from pathlib import Path
from . import core,storage
LABELS={"laughter":"Смех","giggle":"Смех","snicker":"Смех","belly laugh":"Смех","chuckle, chortle":"Смех","shout":"Крик","yell":"Крик","screaming":"Крик","whoop":"Возглас"}
def paths():
    base=Path(os.environ.get("LOCALAPPDATA",str(storage.ROOT)))/"PulseClipAI_Audio"
    py=base/"env"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    bundled=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parents[1]))/"installer"/"audio_model_runner.py"
    runner=bundled if bundled.is_file() else base/"audio_model_runner.py"
    return py,runner,base/"model"
def choose(hits,duration,max_windows=40):
    # Bound expensive inference to promising acoustic windows, deduplicated.
    centers=[]
    if max_windows<=0 or duration<=0:return centers
    for h in sorted(hits,key=lambda h:-h.get("strength",0)):
        try:t=float(h["time"])
        except (ValueError,TypeError,KeyError):continue
        if not math.isfinite(t):continue
        t=max(0,min(duration,t))
        if all(abs(t-x)>=7 for x in centers):centers.append(t)
        if len(centers)>=max_windows:break
    return sorted(centers)
def decode(rows,duration):
    hits=[]
    for row in rows:
        try:t=float(row["time"]);labels=row["labels"]
        except (KeyError,ValueError,TypeError):continue
        if not math.isfinite(t) or not 0<=t<=duration or not isinstance(labels,dict):continue
        matches=[(float(v),LABELS[k.lower()]) for k,v in labels.items() if isinstance(k,str) and k.lower() in LABELS and isinstance(v,(int,float)) and .28<=v<=1]
        if not matches:continue
        conf,label=max(matches)
        hits.append(dict(start=max(0,t-5),end=min(duration,t+5),time=min(t,duration-.001),strength=conf,label=label+" (AST)",evidence="ast"))
    return hits
def model_signature(runner,model):
    """Identity of installed weights/config and runner; no multi-GB hash pass."""
    files=sorted(set(model.glob("*.json"))|set(model.glob("*.safetensors")))
    stamp=[]
    for path in files:
        stat=path.stat();stamp.append((path.name,stat.st_size,stat.st_mtime_ns))
    return hashlib.sha256(json.dumps(stamp).encode()+runner.read_bytes()).hexdigest()

def validated_rows(rows,duration,allowed=None):
    """Only finite AudioSet probabilities, including empty negative results."""
    out={}
    if not isinstance(rows,list):return out
    for row in rows[:250]:
        try:
            t=float(row["time"]);labels=row["labels"]
            if not math.isfinite(t) or not 0<=t<=duration or not isinstance(labels,dict):continue
            if allowed is not None and t not in allowed:continue
            if any(not isinstance(k,str) or type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for k,v in labels.items()):continue
            out[t]={"time":t,"labels":{k:float(v) for k,v in labels.items() if k.lower() in LABELS}}
        except (KeyError,ValueError,TypeError,OverflowError):continue
    return out

def analyze(m,track,hits,stop,progress,log,cfg,cache=None):
    py,runner,model=paths()
    if not (py.is_file() and runner.is_file() and (model/"config.json").is_file()):
        log("AST не установлен. Используются акустические кандидаты; Install_Audio_Model.bat устанавливает опцию.");return []
    from . import audioscan
    levels,_=audioscan.cached_scan(m,[track],None,cache,stop,lambda p:progress(.1*p,"AST: уровни звука"),log)
    # Additional windows not dependent on the voice heuristic, to recover missed laughs.
    vals=levels[track]
    candidates=list(hits)
    if vals:
        import numpy as np
        baseline=float(np.percentile(vals,55))
        for i,v in enumerate(vals):
            if v>=max(-42,baseline+4) and v>=max(vals[max(0,i-3):i+4]):
                candidates.append({"time":i+.5,"strength":.25+min(.2,max(0,v-baseline)/100)})
    centers=choose(candidates,m.duration)
    if not centers:return []
    # Reuse individual windows across different sensitivity settings and
    # interrupted inference. Model/runner changes invalidate prior results.
    key=["ast-window-cache-v2",track,model_signature(runner,model),cfg["neural_device"]]
    known=validated_rows(cache.get(key) if cache else None,m.duration)
    missing=[t for t in centers if t not in known]
    if not missing:
        log(f"AST: {len(centers)} окон из кэша");progress(1,"AST: из кэша")
        return decode([known[t] for t in centers],m.duration)
    reused=len(centers)-len(missing)
    if reused:log(f"AST: {reused} окон из кэша; осталось {len(missing)}")
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp);windows=[]
        for i,t in enumerate(missing):
            core.check_cancel(stop);p=root/f"{i}.wav";a=max(0,t-5)
            core.run(core.ffmpeg("-y","-ss",a,"-i",m.path,"-t",min(10,m.duration-a),"-map",f"0:a:{track}","-vn","-ac","1","-ar","16000","-c:a","pcm_s16le",p),stop,timeout=45)
            windows.append({"time":t,"path":str(p)});progress(.1+.4*(i+1)/len(missing),"AST: подготовка отрывков")
        spec=root/"input.json";res=root/"result.json"
        spec.write_text(json.dumps({"device":cfg["neural_device"],"windows":windows,"result":str(res)}),encoding="utf-8")
        pending=set(missing);found={};device="неизвестно"
        def consume():
            nonlocal device
            try:data=json.loads(res.read_text(encoding="utf-8"))
            except (OSError,ValueError):return
            if not isinstance(data,dict):return
            rows=validated_rows(data.get("rows"),m.duration,pending)
            if isinstance(data.get("device"),str):device=data["device"]
            new={t:r for t,r in rows.items() if t not in found}
            if not new:return
            found.update(new);known.update(new)
            if cache:
                keep=[r for t,r in known.items() if t not in centers]+[known[t] for t in centers if t in known]
                cache.put(key,keep[-200:])
            progress(.55+.44*len(found)/len(missing),f"AST: {reused+len(found)}/{len(centers)} окон")
        progress(.55,"AST: локальный нейросетевой анализ")
        try:core.run([str(py),str(runner),"infer",str(model),str(spec)],stop,timeout=900,on_poll=consume)
        finally:consume()
        if len(found)!=len(missing):raise core.MediaError("AST вернула не все окна; завершённые результаты можно использовать при повторе.")
        log(f"AST: {len(centers)} окон • {device} • {reused} из кэша")
        progress(1,"AST: готово");return decode([known[t] for t in centers],m.duration)
