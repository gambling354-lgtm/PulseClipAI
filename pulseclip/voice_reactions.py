"""Local voice-like acoustic candidates, not an emotion classifier.

100-ms features, independent tracks, no video decoding or model download.
Mixed game audio may contain music/SFX and cannot identify the speaker.
"""
from __future__ import annotations
import math
from bisect import bisect_left, bisect_right
import numpy as np
from . import core, reactions

RATE=8000
FRAME=800

def features(pcm):
    x=np.asarray(pcm,dtype=np.float32).reshape(-1,FRAME)/32768.
    x-=x.mean(axis=1,keepdims=True)
    db=20*np.log10(np.maximum(1e-6,np.sqrt(np.mean(x*x,axis=1))))
    w=x*np.hanning(FRAME)
    spec=np.abs(np.fft.rfft(w,n=2048,axis=1))**2
    ac=np.fft.irfft(spec,n=2048,axis=1)
    # 75–400 Hz: pitched voice-like sound; reject DC and broadband impulses.
    corr=ac[:,20:107]/np.maximum(1e-10,ac[:,0,None])
    ix=np.argmax(corr,axis=1)
    harmonic=corr[np.arange(len(x)),ix]
    pitch=RATE/(ix+20)
    total=spec[:,10:650].sum(axis=1)+1e-10
    mid=spec[:,64:640].sum(axis=1)/total
    return np.column_stack((db,harmonic,pitch,mid))

SENSITIVITY={"strict":4.5,"balanced":3.0,"sensitive":1.5}

def local_baselines(db,voice,global_level):
    """30-second local context sampled every 5 seconds, then interpolated.
    A sparse interval must not invent a speech baseline from background noise.
    The actual voice-like samples need at least two seconds of support.
    """
    n=len(db)
    if not n:return np.empty(0)
    centers=list(range(0,n,50))
    if centers[-1]!=n-1:centers.append(n-1)
    levels=[]
    for i in centers:
        a,b=max(0,i-150),min(n,i+151)
        sample=db[a:b][voice[a:b]]
        if len(sample)>=20:
            levels.append(float(np.percentile(sample,45)))
        else:
            levels.append(global_level)
    return np.interp(np.arange(n),centers,levels)


def _context(voice,lo,hi,duration):
    """Expand to adjacent speech-like runs, bounded to avoid whole conversations."""
    a,b=lo,hi
    pts=np.flatnonzero(voice[max(0,lo-100):min(len(voice),hi+120)])+max(0,lo-100)
    for t in reversed(pts[pts<lo]):
        if a-t>14:break
        a=int(t)
    for t in pts[pts>=hi]:
        if t-b>14:break
        b=int(t)+1
    return max(0,a/10-2),min(duration,b/10+3)

def detect(rows,duration,*,mixed=False,sensitivity="balanced"):
    if not len(rows):return []
    z=np.asarray(rows,dtype=float)
    if z.ndim!=2 or z.shape[1]!=4 or not np.isfinite(z).all() or not math.isfinite(duration) or duration<=0:return []
    z=z[:math.ceil(duration*10)]
    if not len(z):return []
    db,hz,f0,mid=z.T
    voice=(db>-47)&(hz>.36)&(mid>.055)
    # Relative levels remain useful when OBS normalizes the mic.
    baseline=float(np.percentile(db[voice],45)) if voice.any() else -43.
    offset=SENSITIVITY.get(sensitivity,3.)+(2 if mixed else 0)
    # Strict keeps the old conservative global threshold. Balanced and
    # sensitive adapt to quieter speakers or changed OBS gain during a match.
    local_base=np.minimum(local_baselines(db,voice,baseline),baseline+6) if sensitivity!="strict" else np.full(len(db),baseline)
    cutoff=np.clip(local_base+offset,-45 if not mixed else -41,-18)
    if sensitivity=="strict":cutoff=np.clip(cutoff,-41,-18)
    active=voice & (db>=cutoff)
    # A second, mic-only route for noisy / partially unvoiced bursts.
    # Require temporally alternating energy and spectral concentration;
    # stationary noise and isolated impacts are not emotional evidence.
    rough=(db>=np.clip(local_base+6,-36,-17))&(hz>.10)&(mid>.16)&~voice
    if not mixed and sensitivity!="strict":
        active|=rough
    idx=np.flatnonzero(active)
    groups=np.split(idx,np.where(np.diff(idx)>7)[0]+1)
    hits=[]
    for group in groups:
        if len(group)<(7 if mixed else 4):continue
        a,b=int(group[0]),int(group[-1])+1
        if b-a<6 or len(group)/(b-a)<.33:continue
        for lo in range(a,b,100):
            hi=min(b,lo+100); g=group[(group>=lo)&(group<hi)]
            if len(g)<(7 if mixed else 4):continue
            local=db[lo:hi]; peaks=g[np.r_[True,np.diff(g)>1]]
            pulse=len(peaks)>=3 and .15<=float(np.median(np.diff(peaks)))/10<=.65
            voiced=g[voice[g]]
            variation=float(np.ptp(np.percentile(f0[voiced],[10,90]))) if len(voiced)>1 else 0.
            contrast=float(np.percentile(db[g]-local_base[g],75))
            rough_only=len(voiced)<4
            if rough_only:
                if mixed or not pulse or np.ptp(local)<8:continue
            else:
                if mixed and not pulse and (variation<23 or contrast<5):continue
                if not pulse and contrast<2.5 and variation<25:continue
                # A continuous steady loud tone without earlier quieter
                # voice is not sufficient evidence for a reaction.
                if not pulse and variation<10 and np.ptp(local)<2:
                    # Only a brief, distinctly louder utterance following
                    # nearby quieter voice can qualify as a steady burst.
                    recent=voice[max(0,lo-200):lo]
                    if np.sum(recent)<5 or hi-lo>25 or contrast<9:continue
            weight=min(.92,.48+.016*max(0,contrast)+.0015*min(100,variation)+(.13 if pulse else 0))
            if rough_only:weight=min(.70,weight)
            at=int(g[np.argmax(db[g])])
            ca,cb=_context(voice|rough,lo,hi,duration)
            hits.append(dict(start=lo/10,end=min(duration,hi/10),time=min(duration-.001,(at+.5)/10),
                             context_start=ca,context_end=cb,
                             strength=round(weight,3),label="Шумноподобная голосовая реакция" if rough_only else "Смехоподобный ритм" if pulse else "Экспрессивная реплика",
                             evidence="acoustic",contrast=round(contrast,1)))
    return hits

def corroboration(group):
    """Bounded ranking bonus only for temporally aligned types of evidence.
    An AST window is coarse; it cannot establish the exact time or emotion.
    """
    bonus=0.
    acoustic=[h for h in group if h["evidence"]=="acoustic"]
    phrase=[h for h in group if h["evidence"]=="phrase"]
    ast=[h for h in group if h["evidence"]=="ast"]
    def gap(a,b):return max(0,a["start"]-b["end"],b["start"]-a["end"])
    if any(gap(a,b)<=.5 and abs(a["time"]-b["time"])<=2 for a in acoustic for b in phrase):bonus+=.07
    if any(gap(a,b)==0 and abs(a["time"]-b["time"])<=3 for a in acoustic+phrase for b in ast):bonus+=.04
    return round(bonus,2)


def cross_track_context(clips,utterances,duration):
    """Keep a preceding question/setup from another recorded audio track.
    This is temporal conversational context, not speaker diarization or humor detection.
    """
    indexed={}
    for role,rows in utterances.items():
        rows=sorted((r for r in rows if 0<r["end"]-r["start"]<=8 and ("?" in r["text"] or reactions.SETUP.search(r["text"]))),key=lambda r:r["end"])
        indexed[role]=([r["end"] for r in rows],rows)
    for c in clips:
        d=c.score_details;role=d.get("voice_role");event=d.get("voice_start")
        if event is None:continue
        options=[]
        for other,(ends,rows) in indexed.items():
            if other==role:continue
            for r in rows[bisect_left(ends,event-4):bisect_right(ends,event+.05)]:
                options.append((r["end"],r["start"],other))
        if not options:continue
        end,start,other=max(options)
        c.start=max(0,min(c.start,start-.5));c.end=min(duration,c.end)
        d["dialogue_setup"]=[start,end];d["dialogue_setup_role"]=other
        c.reasons.append("Возможная реплика-подводка с другой аудиодорожки; говорящий не установлен")
    return clips


def fuse_hits(hits):
    """Fuse corroborating hits by anchor proximity, not their padded video windows."""
    groups=[]
    for h in sorted(hits,key=lambda h:h["time"]):
        if groups and h["time"]-groups[-1][0]["time"]<=3:
            groups[-1].append(h)
        else:groups.append([h])
    out=[]
    for group in groups:
        best=max(group,key=lambda h:(h["evidence"]=="ast",h["strength"]))
        narrower=[h for h in group if h["evidence"]!="ast"] or group
        a=min(h["start"] for h in narrower);b=max(h["end"] for h in narrower)
        # AST classifies the whole window. Use an actual narrower acoustic or
        # phrase anchor rather than clipping the model's window center to an edge.
        located=max(narrower,key=lambda h:(h["evidence"]=="phrase",h["strength"]))
        bonus=corroboration(group)
        out.append({**best,"start":a,"end":b,"time":max(a,min(b,located["time"])),
                    "context_start":min(h.get("context_start",h.get("setup_start",h["start"])) for h in group),
                    "context_end":max(h.get("context_end",h["end"]) for h in group),
                    "strength":min(1.,max(h["strength"] for h in group)+bonus),"corroboration":bonus,
                    "evidences":sorted({h["evidence"] for h in group}),
                    "labels":list(dict.fromkeys(h["label"] for h in group))})
    return out

def clip_bounds(h,duration):
    a=max(0,min(h["start"]-8,h.get("context_start",h["start"])))
    b=min(duration,max(h["end"]+9,h.get("context_end",h["end"])))
    return a,b

def scan(media,track,stop,progress,cache=None,mixed=False,sensitivity="balanced"):
    key=["voice-reaction-v4",track,bool(mixed),sensitivity]
    prior=cache.get(key) if cache else None
    if isinstance(prior,list):progress(1);return prior
    feature_key=["voice-features-v1",track]
    prior_rows=cache.get(feature_key) if cache else None
    data=None
    if isinstance(prior_rows,list):
        try:
            val=np.asarray(prior_rows,dtype=np.float32)
            expected=math.ceil(media.duration*10)
            if val.ndim==2 and val.shape[1]==4 and abs(len(val)-expected)<=2 and np.isfinite(val).all():
                data=val
        except (ValueError,TypeError):pass
    if data is None:
        args=core.ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-sn","-dn","-ac","1","-af",
                         f"aresample={RATE}:async=1:first_pts=0,apad=whole_dur={media.duration:.6f}",
                         "-t",media.duration,"-ar",RATE,"-f","s16le","pipe:1")
        rows=[];n=0
        for raw in core.pipe_blocks(args,RATE*2*5,stop):
            x=np.frombuffer(raw[:len(raw)//2*2],dtype="<i2")
            if len(x)%FRAME:x=np.pad(x,(0,FRAME-len(x)%FRAME))
            if len(x):rows.append(features(x));n+=len(x)
            progress(min(.95,n/RATE/media.duration*.95))
        if not rows:raise core.MediaError("Пустая аудиодорожка")
        # Quantize once so a warm cache and cold scan use exactly the same values.
        data=np.round(np.concatenate(rows),3).astype(np.float32)
        core.check_cancel(stop)
        if cache and len(data)<=72000:cache.put(feature_key,np.round(data.astype(float),3).tolist())
    core.check_cancel(stop)
    result=detect(data,media.duration,mixed=mixed,sensitivity=sensitivity)
    if cache:cache.put(key,result)
    progress(1);return result

def analyze(media,game,mic,stop,progress,log,cache,prefs,speech=False,device="cpu"):
    tracks=[]
    if mic is not None:tracks.append((mic,False,"Микрофон"))
    if game is not None and game!=mic:tracks.append((game,True,"Игровая дорожка (возможна команда)"))
    if not tracks:
        log("Поиск реакций: не выбраны аудиодорожки");progress(1,"Нет аудиодорожек");return []
    candidates=[];utterances={}
    for i,(track,mixed,role) in enumerate(tracks):
        core.check_cancel(stop)
        def stage(p,label):progress((i+p)/len(tracks),f"{role}: {label}")
        try: hits=scan(media,track,stop,lambda p:stage(p*(.35 if prefs.get("neural_audio") else .45 if speech else 1),"голосовые признаки"),cache,mixed,prefs.get("reaction_sensitivity","balanced"))
        except (core.MediaError,OSError,ValueError) as e:
            log(f"{role}: {e}");hits=[]
        if prefs.get("neural_audio"):
            from . import neural_audio
            try:
                neural=neural_audio.analyze(media,track,hits,stop,lambda p,s:stage(.35+.35*p,s),log,prefs,cache)
                hits.extend(neural)
            except (core.MediaError,OSError,ValueError,KeyError,TypeError) as e:
                log(f"{role}: AST недоступен: {e}")
        rows=[]
        if speech:
            try:
                key=["speech",track,prefs["speech_model"],"auto","timeline-v3-confidence"]
                rows=cache.get(key) if cache else None
                if rows is None:
                    rows=core.speech_segments(media,track,prefs["speech_model"],device,stop,lambda p:stage((.70+.30*p if prefs.get("neural_audio") else .45+.55*p),"распознавание речи"),log)
                    if cache:cache.put(key,rows)
                rows=reactions.sanitize_segments(rows,media.duration)
                for h in reactions.candidates(rows,[],media.duration):
                    hits.append({**h,"evidence":"phrase"})
            except (core.MediaError,OSError,ValueError,TypeError) as e:
                rows=[];log(f"{role}: распознавание речи недоступно: {e}")
        hits=fuse_hits(hits)
        rows=[seg for seg in rows if reactions.trusted(seg) and seg["end"]-seg["start"]<=18]
        utterances[role]=rows
        starts=[seg["start"] for seg in rows]
        for h in hits:
            if h["start"]>=media.duration or h["end"]<=h["start"]:continue
            a,b=clip_bounds(h,media.duration)
            # Include nearby utterances without cascading through long dialogue.
            for seg in rows[bisect_left(starts,h["start"]-26):bisect_right(starts,h["end"]+8)]:
                if seg["end"]>=h["start"]-8:
                    a=max(0,min(a,seg["start"]-.5));b=min(media.duration,max(b,seg["end"]+1))
            if b-a<.25:continue
            strength=h["strength"]
            candidates.append(core.Clip(a,b,round(48+48*strength)-(5 if mixed else 0),
                [role, h["label"], "Признаки голоса и динамики" if h["evidence"]=="acoustic" else "Нейросеть AudioSet AST: акустический класс, не эмоция" if h["evidence"]=="ast" else "Распознанная фраза"],
                category="Кандидат • "+h["label"],anchor=h["time"],
                score_details={"voice_reaction":True,"voice_role":role,"voice_start":h["start"],"voice_end":h["end"],"voice_evidence":h["evidence"],"voice_evidences":h["evidences"],"voice_labels":h["labels"],"voice_corroboration":h["corroboration"]}))
            if h["corroboration"]:candidates[-1].reasons.append("Совпадение разных голосовых признаков по времени; приоритет повышен")
        stage(1,"готово")
        log(f"{role}: {len(hits)} голосовых кандидатов")
    return cross_track_context(candidates,utterances,media.duration)

def merge(exact,guesses,limit=12):
    """Preserve every verified kill; deduplicate overlapping voice reactions."""
    chosen=list(exact);added=0
    for c in sorted(guesses,key=lambda x:(-x.score,x.start)):
        a,b=c.score_details["voice_start"],c.score_details["voice_end"]
        covered=next((p for p in exact if p.start<=a and p.end>=b),None)
        if covered is not None:
            reason=c.reasons[0]+": "+c.reasons[1]
            if reason not in covered.reasons:covered.reasons.insert(0,reason)
            covered.score_details["has_voice_reaction"]=True
            evidence=covered.score_details.setdefault("voice_sources",[])
            role=c.score_details.get("voice_role",c.reasons[0])
            if role not in evidence:evidence.append(role)
            continue
        duplicate=next((p for p in chosen if p.score_details.get("voice_reaction") and
                        p.anchor is not None and c.anchor is not None and abs(p.anchor-c.anchor)<=2.0),None)
        if duplicate is not None:
            duplicate.start=min(duplicate.start,c.start);duplicate.end=max(duplicate.end,c.end)
            duplicate.score_details["voice_start"]=min(duplicate.score_details["voice_start"],a)
            duplicate.score_details["voice_end"]=max(duplicate.score_details["voice_end"],b)
            roles=duplicate.score_details.setdefault("voice_sources",[duplicate.score_details.get("voice_role",duplicate.reasons[0])])
            role=c.score_details.get("voice_role",c.reasons[0])
            if role not in roles:roles.append(role)
            for reason in c.reasons:
                if reason not in duplicate.reasons:duplicate.reasons.append(reason)
            continue
        if added>=limit:continue
        # Preserve event itself, allow contextual overlap when necessary.
        chosen.append(c);added+=1
    return sorted(chosen,key=lambda c:(c.start,c.end))
