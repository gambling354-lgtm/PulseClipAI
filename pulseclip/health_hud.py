"""Experimental fixed Dota HUD health-bar recovery candidate detector.
No hero identity, numerical OCR or verified survival semantics."""
from __future__ import annotations
import numpy as np
from . import core
# Standard 16:9 player HUD; from supplied user's screenshot, normalized.
DEFAULT_ROI=(.343,.944,.285,.025)
WIDTH,HEIGHT=144,12

def fraction(raw):
    a=np.frombuffer(raw,dtype=np.uint8)
    if a.size!=WIDTH*HEIGHT*3:return None
    a=a.reshape(HEIGHT,WIDTH,3).astype(np.int16)
    r,g,b=a[:,:,0],a[:,:,1],a[:,:,2]
    # white digits are excluded; aggregate over rows to bridge text gaps
    green=(g>=45)&(g-r>=15)&(g-b>=20)&(g>=r*1.14)
    # Some HUD themes shift a low health fill toward amber/red.
    amber=(r>=95)&(g>=55)&(r>=g*.95)&(g-b>=30)&(r-b>=40)
    red=(r>=100)&(r-g>=45)&(r-b>=45)
    col=(green|amber|red).mean(axis=0)>=.27
    if col[:8].sum()<3:return None
    # Find longest left-attached fill; tolerate short text holes, reject
    # arbitrary non-bar green regions or disconnected fills.
    last=0;gap=0
    for i,v in enumerate(col):
        if v:last=i+1;gap=0
        else:
            gap+=1
            if gap>=9:break
    if last<4 or col[:last].mean()<.58 or col[last+8:].sum()>max(4,(WIDTH-last)*.19):return None
    return min(1.,last/WIDTH)

def recoveries(values,duration):
    # Need clear preceding health, low for 2+ frames, then sustained recovery.
    # Unknown/empty bar or abrupt cut invalidates a recovery, not a death classification.
    hits=[];last_hit=-100
    for i in range(4,len(values)-4):
        cur=values[i]
        if cur is None or cur>.23 or i-last_hit<25:continue
        prior=[v for v in values[max(0,i-15):i] if v is not None]
        if len(prior)<3 or max(prior)<.48:continue
        low=values[i:i+3]
        if any(v is None or v>.30 for v in low):continue
        for j in range(i+3,min(len(values)-2,i+25)):
            span=values[i:j+3]
            if any(v is None for v in span):break
            if min(values[j:j+3])>=.40:
                if max(abs(x-y) for x,y in zip(span,span[1:]))>.45:break
                a=max(0.,i-12);b=min(duration,j+10.)
                if b>a:
                    hits.append(core.Clip(a,b,78,["Полоса HUD: низкое здоровье → восстановление","Возможное спасение; герой и причина не подтверждены"],
                        category="Кандидат • спасение на низком HP",anchor=float(i),score_details={"hp_recovery":True,"low_at":float(i),"recovered_at":float(j)}))
                    last_hit=j
                break
    return hits

def scan(media,stop,progress,log,cache=None,roi=DEFAULT_ROI):
    if abs(media.width/media.height-16/9)>.12:
        log("Поиск HP пропущен: нестандартный формат");progress(1);return []
    key=["hp-hud-v1",list(roi)]
    rows=cache.get(key) if cache else None
    if rows is None:
        x,y,w,h=roi
        left=int(x*media.width)//2*2;top=int(y*media.height)//2*2
        cw=max(2,int(w*media.width)//2*2);ch=max(2,int(h*media.height)//2*2)
        graph=f"crop={cw}:{ch}:{left}:{top},scale={WIDTH}:{HEIGHT},format=rgb24"
        # Probe spread-out frames first: skip a long failed pass on shifted HUD.
        samples=[]
        for i,q in enumerate((.08,.22,.38,.54,.70,.86)):
            core.check_cancel(stop)
            raw=core.run(core.ffmpeg("-ss",max(0,min(media.duration-.08,media.duration*q)),"-threads","2","-i",media.path,"-an","-frames:v",1,"-vf",graph,"-threads","1","-f","rawvideo","pipe:1"),stop,timeout=20)
            samples.append(fraction(raw))
            progress((i+1)*.025)
        if sum(v is not None for v in samples)<2:
            log("HP: контрольные кадры не подтверждают положение полосы; полный проход пропущен.")
            progress(1);return []
        args=core.ffmpeg("-threads","3","-i",media.path,"-an","-sn","-dn","-vf",
            "fps=1,"+graph,"-threads","1","-f","rawvideo","pipe:1")
        rows=[]
        for raw in core.pipe_blocks(args,WIDTH*HEIGHT*3,stop):
            rows.append(fraction(raw))
            if len(rows)%15==0:progress(.15+.85*min(1,len(rows)/media.duration))
        if cache:cache.put(key,rows)
    good=sum(x is not None for x in rows)
    log(f"HP HUD: {good}/{len(rows)} кадров читаются как зелёная полоса")
    progress(1)
    if not rows or good/len(rows)<.30:
        log("HP HUD: недостаточная читаемость. Кандидаты спасения не создаются.")
        return []
    return recoveries(rows,media.duration)
