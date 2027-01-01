"""Optional local AudioSet AST classifier. Acoustic labels, NOT emotion inference."""
import json,os,sys,math,tempfile,hashlib,wave
from bisect import bisect_left
from collections import deque
from pathlib import Path
from . import core,storage
LABELS={"laughter":"Смех","giggle":"Смех","snicker":"Смех","belly laugh":"Смех","chuckle, chortle":"Смех","shout":"Крик","yell":"Крик","screaming":"Крик","whoop":"Возглас"}
def paths():
    base=Path(os.environ.get("LOCALAPPDATA",str(storage.ROOT)))/"PulseClipAI_Audio"
    py=base/"env"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    bundled=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parents[1]))/"installer"/"audio_model_runner.py"
    runner=bundled if bundled.is_file() else base/"audio_model_runner.py"
    return py,runner,base/"model"
WINDOW_CACHE="ast-window-cache-v3-aligned"
RATE=16000

def window_budget(duration,coverage="balanced"):
    """Bound runtime and memory; values are windows per audio track."""
    if coverage=="fast":return min(40,max(16,math.ceil(duration/90)))
    if coverage=="deep":return min(160,max(40,math.ceil(duration/25)))
    return min(80,max(24,math.ceil(duration/50)))

def choose(hits,duration,max_windows=40):
    """Retain strong hits, then reserve half the budget for temporal coverage.
    Only evidence-backed candidates enter the pool; no silent blind windows.
    """
    if max_windows<=0 or not math.isfinite(duration) or duration<=0:return []
    candidates=[]
    for h in hits:
        try:t=float(h["time"]);score=float(h.get("strength",0))
        except (ValueError,TypeError,KeyError,OverflowError,AttributeError):continue
        if not math.isfinite(t) or not math.isfinite(score) or score<=0 or not 0<=t<duration:continue
        candidates.append((score,t))
    candidates.sort(key=lambda x:(-x[0],x[1]))
    centers=[]
    def add(t):
        j=bisect_left(centers,t)
        if (j and t-centers[j-1]<7) or (j<len(centers) and centers[j]-t<7):return False
        centers.insert(j,t);return True
    # Short recordings and small candidate pools preserve ordinary strongest-first selection.
    global_limit=max(1,(max_windows+1)//2)
    for _,t in candidates:
        add(t)
        if len(centers)>=global_limit:break
    sections=max(1,min(24,math.ceil(duration/300),max_windows))
    queues=[deque() for _ in range(sections)]
    def section(t):return min(sections-1,int(t/duration*sections))
    for score,t in candidates:queues[section(t)].append((score,t))
    counts=[0]*sections
    for t in centers:counts[section(t)]+=1
    while len(centers)<max_windows:
        available=[i for i,q in enumerate(queues) if q]
        if not available:break
        i=min(available,key=lambda j:(counts[j],-queues[j][0][0],j))
        _,t=queues[i].popleft()
        if add(t):counts[i]+=1
    return centers

def cached_voice_levels(cache,track,duration):
    """Reuse the already decoded 100-ms RMS features for AST peak proposals.
    They are DC-corrected, so deliberately not written to the generic audio cache.
    """
    if cache is None:return None
    import numpy as np
    raw=cache.get(["voice-features-v1",track])
    if not isinstance(raw,list):return None
    try:
        rows=np.asarray(raw,dtype=float);expected=math.ceil(duration*10)
        if rows.ndim!=2 or rows.shape[1]!=4 or abs(len(rows)-expected)>2 or not np.isfinite(rows).all():return None
        db=rows[:expected,0]
        if not len(db) or np.any((db< -121)|(db>1)):return None
        power=np.power(10.,db/10)
        return [float(10*np.log10(max(1e-12,float(np.mean(power[i:i+10]))))) for i in range(0,len(power),10)]
    except (ValueError,TypeError,OverflowError):return None


def acoustic_candidates(vals,duration):
    """Additional locally prominent peaks, even after volume changes.
    Ignore stationary plateaus and tiny levels; one representative per plateau.
    """
    if not len(vals):return []
    import numpy as np
    z=np.asarray(vals,dtype=float)[:math.ceil(duration)]
    if not len(z) or not np.isfinite(z).all():return []
    out=[];i=0
    while i<len(z):
        j=i+1
        while j<len(z) and abs(z[j]-z[i])<.15:j+=1
        mid=(i+j-1)//2;v=z[mid]
        local=z[max(0,i-15):min(len(z),j+15)]
        contrast=float(v-np.median(local))
        vicinity=z[max(0,i-3):min(len(z),j+3)]
        if (j-i<=7 and v>=-48 and contrast>=5 and v>=max(vicinity)-.15):
            t=min(duration-.001,mid+.5)
            if t>=0:out.append({"time":t,"strength":.25+min(.20,contrast/100)})
        i=j
    return out

def window_bounds(t,duration):
    a=max(0,t-5);return a,min(duration,a+10)

def extract_windows(media,track,centers,root,stop,progress):
    """One aligned mono PCM pass. Store only requested windows, not the
    recording. Exact sample ranges; no per-window video seek.
    """
    spans=[]
    for i,t in enumerate(sorted(set(centers))):
        a,b=window_bounds(t,media.duration)
        start,end=round(a*RATE),round(b*RATE)
        if end<=start:raise core.MediaError("Пустое окно AST")
        spans.append((start,end,{"time":t,"path":str(root/f"{i}.wav")}))
    if not spans:return []
    end_all=max(b for a,b,w in spans)
    args=core.ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-sn","-dn","-ac","1","-af",
                     f"aresample={RATE}:async=1:first_pts=0,apad=whole_dur={end_all/RATE:.6f}",
                     "-t",f"{end_all/RATE:.6f}","-ar",RATE,"-f","s16le","pipe:1")
    active=[];next_i=0;offset=0;finished=0
    try:
        for raw in core.pipe_blocks(args,RATE*2*5,stop):
            core.check_cancel(stop)
            if len(raw)%2:raise core.MediaError("Неполный PCM-сэмпл AST")
            right=offset+len(raw)//2
            while next_i<len(spans) and spans[next_i][0]<right:
                a,b,item=spans[next_i];next_i+=1
                if a<offset:raise core.MediaError("Нарушена временная сетка AST")
                w=wave.open(item["path"],"wb")
                try:w.setnchannels(1);w.setsampwidth(2);w.setframerate(RATE)
                except BaseException:w.close();raise
                active.append((a,b,w))
            remaining=[]
            for a,b,w in active:
                lo=max(a,offset);hi=min(b,right)
                if hi>lo:w.writeframesraw(raw[2*(lo-offset):2*(hi-offset)])
                if right>=b:w.close();finished+=1
                else:remaining.append((a,b,w))
            active=remaining;offset=right
            progress(min(1,offset/end_all))
        if finished!=len(spans):raise core.MediaError("Декодер не подготовил все окна AST")
    finally:
        for _,_,w in active:w.close()
    progress(1)
    return [item for _,_,item in spans]

def decode(rows,duration):
    hits=[]
    for row in rows:
        try:t=float(row["time"]);labels=row["labels"]
        except (KeyError,ValueError,TypeError):continue
        if not math.isfinite(t) or not 0<=t<=duration or not isinstance(labels,dict):continue
        matches=[(float(v),LABELS[k.lower()]) for k,v in labels.items() if isinstance(k,str) and k.lower() in LABELS and isinstance(v,(int,float)) and .28<=v<=1]
        if not matches:continue
        conf,label=max(matches)
        a,b=window_bounds(t,duration)
        if b>a:hits.append(dict(start=a,end=b,time=min(t,duration-.001),strength=conf,label=label+" (AST)",evidence="ast"))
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
    for row in rows[:500]:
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
    vals=cached_voice_levels(cache,track,m.duration)
    if vals is None:
        levels,_=audioscan.cached_scan(m,[track],None,cache,stop,lambda p:progress(.1*p,"AST: уровни звука"),log)
        vals=levels[track]
    else:
        log("AST: использованы готовые голосовые уровни; повторное декодирование не требуется")
        progress(.1,"AST: голосовые уровни из кэша")
    candidates=list(hits)+acoustic_candidates(vals,m.duration)
    limit=window_budget(m.duration,cfg.get("neural_coverage","balanced"))
    centers=choose(candidates,m.duration,limit)
    log(f"AST: {len(centers)} окон из {len(candidates)} кандидатов (лимит {limit} на дорожку, распределение по записи)")
    if not centers:return []
    # Reuse individual windows across different sensitivity settings and
    # interrupted inference. Model/runner changes invalidate prior results.
    key=[WINDOW_CACHE,track,model_signature(runner,model),cfg["neural_device"]]
    known=validated_rows(cache.get(key) if cache else None,m.duration)
    missing=[t for t in centers if t not in known]
    if not missing:
        log(f"AST: {len(centers)} окон из кэша");progress(1,"AST: из кэша")
        return decode([known[t] for t in centers],m.duration)
    reused=len(centers)-len(missing)
    if reused:log(f"AST: {reused} окон из кэша; осталось {len(missing)}")
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)
        windows=extract_windows(m,track,missing,root,stop,lambda p:progress(.1+.4*p,"AST: подготовка отрывков одним проходом"))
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
                cache.put(key,keep[-400:])
            progress(.55+.44*len(found)/len(missing),f"AST: {reused+len(found)}/{len(centers)} окон")
        progress(.55,"AST: локальный нейросетевой анализ")
        try:core.run([str(py),str(runner),"infer",str(model),str(spec)],stop,timeout=max(900,30*len(missing)),on_poll=consume)
        finally:consume()
        if len(found)!=len(missing):raise core.MediaError("AST вернула не все окна; завершённые результаты можно использовать при повторе.")
        log(f"AST: {len(centers)} окон • {device} • {reused} из кэша")
        progress(1,"AST: готово");return decode([known[t] for t in centers],m.duration)
