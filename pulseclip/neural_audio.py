"""Optional local AudioSet AST classifier. Acoustic labels, NOT emotion inference."""
import json,os,sys,math,tempfile
from pathlib import Path
from . import core,storage
LABELS={"laughter":"Смех","giggle":"Смех","snicker":"Смех","belly laugh":"Смех","chuckle, chortle":"Смех","shout":"Крик","yell":"Крик","screaming":"Крик","whoop":"Возглас"}
def paths():
    base=Path(os.environ.get("LOCALAPPDATA",str(storage.ROOT)))/"PulseClipAI_Audio"
    py=base/"env"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    runner=base/"audio_model_runner.py"
    return py,runner,base/"model"
def choose(hits,duration,max_windows=40):
    # Bound expensive inference to promising acoustic windows, deduplicated.
    centers=[]
    for h in sorted(hits,key=lambda h:-h.get("strength",0)):
        t=max(0,min(duration,float(h["time"])))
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
    key=["ast-audioset-v1",track,centers]
    prior=cache.get(key) if cache else None
    if isinstance(prior,list):return decode(prior,m.duration)
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp);windows=[]
        for i,t in enumerate(centers):
            core.check_cancel(stop);p=root/f"{i}.wav";a=max(0,t-5)
            core.run(core.ffmpeg("-y","-ss",a,"-i",m.path,"-t",min(10,m.duration-a),"-map",f"0:a:{track}","-vn","-ac","1","-ar","16000","-c:a","pcm_s16le",p),stop,timeout=45)
            windows.append({"time":t,"path":str(p)});progress(.5*(i+1)/len(centers),"AST: подготовка отрывков")
        spec=root/"input.json";res=root/"result.json"
        spec.write_text(json.dumps({"device":cfg["neural_device"],"windows":windows,"result":str(res)}),encoding="utf-8")
        progress(.55,"AST: локальный нейросетевой анализ")
        core.run([str(py),str(runner),"infer",str(model),str(spec)],stop,timeout=900)
        data=json.loads(res.read_text(encoding="utf-8"));rows=data["rows"]
        if not isinstance(rows,list):raise ValueError("Неверный ответ аудиомодели")
        log(f"AST: {len(rows)} окон • {data['device']}")
        if cache:cache.put(key,rows)
        progress(1,"AST: готово");return decode(rows,m.duration)
