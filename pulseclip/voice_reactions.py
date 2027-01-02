"""Local voice-like acoustic candidates, not an emotion classifier.

100-ms features, independent tracks, no video decoding or model download.
Mixed game audio may contain music/SFX and cannot identify the speaker.
"""
from __future__ import annotations
import math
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
    # 75–570 Hz: include high-pitched exclamations; reject DC/broadband impulses.
    corr=ac[:,14:107]/np.maximum(1e-10,ac[:,0,None])
    ix=np.argmax(corr,axis=1)
    harmonic=corr[np.arange(len(x)),ix]
    pitch=RATE/(ix+14)
    total=spec[:,10:650].sum(axis=1)+1e-10
    mid=spec[:,64:640].sum(axis=1)/total
    return np.column_stack((db,harmonic,pitch,mid))

def detect(rows,duration,*,mixed=False):
    if not len(rows):return []
    z=np.asarray(rows); db,hz,f0,mid=z.T
    voice=(db>-47)&(hz>.36)&(mid>.055)
    if not voice.any():return []
    baseline=float(np.percentile(db[voice],45))
    pitch_base=float(np.percentile(f0[voice],50))
    # Cap the baseline for brief loud-only recordings. Require more evidence
    # from mixed game sound, where spell effects and music can mimic voice.
    cutoff=max(-39,min(-18,baseline+(5 if mixed else 3)))
    # Pitch jumps can indicate surprise even when the microphone compressor
    # keeps volume nearly constant. Require voiced evidence, and stricter
    # contrast on the game mix to reduce music/SFX false positives.
    pitch_jump=voice & (f0>=max(pitch_base*1.35,pitch_base+45))
    active=voice & ((db>=cutoff) | (pitch_jump & (db>=baseline-(0 if mixed else 4))))
    idx=np.flatnonzero(active)
    groups=np.split(idx,np.where(np.diff(idx)>7)[0]+1)
    hits=[]
    for group in groups:
        if len(group)<(7 if mixed else 4):continue
        a,b=int(group[0]),int(group[-1])+1
        if b-a<(6 if mixed else 4) or len(group)/(b-a)<.33:continue
        # Long passages are broken into reviewable sections, not one huge clip.
        for lo in range(a,b,100):
            hi=min(b,lo+100); g=group[(group>=lo)&(group<hi)]
            if len(g)<(7 if mixed else 4):continue
            local=db[lo:hi]; peaks=g[np.r_[True,np.diff(g)>1]]
            pulse=len(peaks)>=3 and 0.15<=float(np.median(np.diff(peaks)))/10<=.65
            variation=float(np.percentile(f0[g],90)-np.percentile(f0[g],10))
            contrast=float(np.percentile(db[g],75)-baseline)
            high=bool(np.mean(pitch_jump[g])>=.55)
            if mixed and not pulse and (variation<23 or contrast<5) and not (high and contrast>=3):continue
            if not pulse and not high and contrast<2.5 and variation<25:continue
            weight=min(.92,.48+.016*max(0,contrast)+.0015*min(100,variation)+(.13 if pulse else 0)+(.12 if high else 0))
            at=int(g[np.argmax(db[g])])
            hits.append(dict(start=lo/10,end=min(duration,hi/10),time=min(duration-.001,(at+.5)/10),
                             strength=round(weight,3),label="Смехоподобный ритм" if pulse else "Высокий эмоциональный возглас" if high else "Экспрессивная реплика",
                             evidence="acoustic",contrast=round(contrast,1)))
    return hits

def scan(media,track,stop,progress,cache=None,mixed=False):
    key=["voice-reaction-v2",track,bool(mixed)]
    prior=cache.get(key) if cache else None
    if isinstance(prior,list):progress(1);return prior
    args=core.ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-sn","-dn","-ac","1","-af",
                     f"aresample={RATE}:async=1:first_pts=0,apad=whole_dur={media.duration:.6f}",
                     "-t",media.duration,"-ar",RATE,"-f","s16le","pipe:1")
    rows=[];n=0
    for raw in core.pipe_blocks(args,RATE*2*5,stop):
        x=np.frombuffer(raw[:len(raw)//2*2],dtype="<i2")
        if len(x)%FRAME:x=np.pad(x,(0,FRAME-len(x)%FRAME))
        if len(x):rows.append(features(x));n+=len(x)
        progress(min(1,n/RATE/media.duration))
    if not rows:raise core.MediaError("Пустая аудиодорожка")
    result=detect(np.concatenate(rows),media.duration,mixed=mixed)
    if cache:cache.put(key,result)
    progress(1);return result

def analyze(media,game,mic,stop,progress,log,cache,prefs,speech=False,device="cpu"):
    tracks=[]
    if mic is not None:tracks.append((mic,False,"Микрофон"))
    if game is not None and game!=mic:tracks.append((game,True,"Игровая дорожка (возможна команда)"))
    if not tracks:
        log("Поиск реакций: не выбраны аудиодорожки");progress(1,"Нет аудиодорожек");return []
    candidates=[]
    for i,(track,mixed,role) in enumerate(tracks):
        core.check_cancel(stop)
        def stage(p,label):progress((i+p)/len(tracks),f"{role}: {label}")
        try: hits=scan(media,track,stop,lambda p:stage(p*(.35 if prefs.get("neural_audio") else .45 if speech else 1),"голосовые признаки"),cache,mixed)
        except (core.MediaError,OSError,ValueError) as e:
            log(f"{role}: {e}");hits=[]
        if prefs.get("neural_audio"):
            from . import neural_audio
            try:
                neural=neural_audio.analyze(media,track,hits,stop,lambda p,s:stage(.35+.35*p,s),log,prefs,cache)
                hits.extend(neural)
            except (core.MediaError,OSError,ValueError,KeyError,TypeError) as e:
                log(f"{role}: AST недоступен: {e}")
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
            except (core.MediaError,OSError,ValueError,TypeError) as e:log(f"{role}: распознавание речи недоступно: {e}")
        for h in hits:
            if h["start"]>=media.duration or h["end"]<=h["start"]:continue
            a=max(0,min(h["start"],h.get("setup_start",h["start"]))-8)
            b=min(media.duration,h["end"]+9)
            if b-a<.25:continue
            strength=h["strength"]
            candidates.append(core.Clip(a,b,round(48+48*strength)-(5 if mixed else 0),
                [role, h["label"], "Признаки голоса и динамики" if h["evidence"]=="acoustic" else "Нейросеть AudioSet AST: акустический класс, не эмоция" if h["evidence"]=="ast" else "Распознанная фраза"],
                category="Кандидат • "+h["label"],anchor=h["time"],
                score_details={"voice_reaction":True,"voice_role":role,"voice_start":h["start"],"voice_end":h["end"],"voice_evidence":h["evidence"]}))
        stage(1,"готово")
        log(f"{role}: {len(hits)} голосовых кандидатов")
    return candidates

def merge(exact,guesses,limit=12):
    """Preserve every verified kill; deduplicate overlapping voice reactions."""
    chosen=list(exact);added=0
    for c in sorted(guesses,key=lambda x:(-x.score,x.start)):
        a,b=c.score_details["voice_start"],c.score_details["voice_end"]
        covered=next((p for p in chosen if p.start<=a and p.end>=b),None)
        if covered is not None:
            reason=c.reasons[0]+": "+c.reasons[1]
            if reason not in covered.reasons:covered.reasons.insert(0,reason)
            covered.score_details["has_voice_reaction"]=True
            continue
        if added>=limit:continue
        # Preserve event itself, allow contextual overlap when necessary.
        chosen.append(c);added+=1
    return sorted(chosen,key=lambda c:(c.start,c.end))
