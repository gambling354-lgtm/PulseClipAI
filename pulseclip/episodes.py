"""Conservative temporal evidence. Neither detector identifies game semantics or humor."""
from __future__ import annotations
from statistics import median
import math

ACOUSTIC_RATE=8

def combat(game,motion,duration,limit=240,check=lambda:None,target=60,recall=False):
    """High-recall gameplay activity spans from independent game/motion cues.

    The previous detector required both normalized signals to exceed .32 in
    every active second. That misses quiet kills, static-camera fights and
    events whose audio is mixed low. Here adaptive high/low thresholds permit
    one strong cue plus a weaker corroborating cue, tolerate short gaps and
    preserve the full episode span. Results are activity candidates, not
    verified teamfights or proof of player participation.
    """
    if not game or not motion:return []
    if not recall:
        # Conservative legacy detector for balanced/reaction profiles.
        n=min(len(game),len(motion),math.ceil(duration))
        if n<3:return []
        joint=[.65*min(g,v)+.175*(g+v) for g,v in zip(game[:n],motion[:n])]
        active=[g>=.32 and v>=.32 and j>=.38 for g,v,j in zip(game[:n],motion[:n],joint)]
        prefix=[0.];weighted=[0.];counts=[0]
        for j,on in zip(joint,active):
            prefix.append(prefix[-1]+j);weighted.append(weighted[-1]+(j if on else 0));counts.append(counts[-1]+int(on))
        groups=[];hits=[]
        for i,yes in enumerate(active):
            if i%1024==0:check()
            if not yes:continue
            if hits and i-hits[-1]>4:groups.append(hits);hits=[]
            hits.append(i)
        if hits:groups.append(hits)
        out=[]
        for times in groups:
            check();a,b=times[0],times[-1]+1
            if len(times)<3 or len(times)/(b-a)<.55:continue
            avg=(weighted[b]-weighted[a])/len(times)
            lo,hi=max(0,a-25),min(n,b+25);surrounding=hi-lo-(b-a)
            background=(prefix[hi]-prefix[lo]-prefix[b]+prefix[a])/surrounding if surrounding else avg
            contrast=max(0,avg-background)
            if contrast<.10:continue
            width=min(b-a,max(1,round(target*.78)));mid=(a+b-width)/2;best=a;best_key=None
            for candidate in range(a,b-width+1):
                if (candidate-a)%1024==0:check()
                finish=candidate+width
                key=(round((weighted[finish]-weighted[candidate])+.15*(counts[finish]-counts[candidate]),9),-abs(candidate-mid),-candidate)
                if best_key is None or key>best_key:best,best_key=candidate,key
            finish=best+width;local=[i for i in times if best<=i<finish]
            anchor=max(local or times,key=lambda i:(sum(joint[max(a,i-1):min(b,i+2)])/len(joint[max(a,i-1):min(b,i+2)]),-abs(i-(best+finish-1)/2)))
            strength=min(1.,.55*avg+.30*min(1,contrast/.5)+.15*min(1,len(times)/7))
            out.append({"time":min(duration-1e-6,anchor+.5),"start":float(a),"end":min(duration,float(b)),"focus_start":float(best),"focus_end":min(duration,float(finish)),"active_seconds":len(times),"strength":round(strength,4),"label":"Совместная игровая активность","contrast":round(contrast,4)})
        return sorted(sorted(out,key=lambda h:(-h["strength"],h["time"]))[:limit],key=lambda h:h["time"])
    n=min(len(game),len(motion),math.ceil(duration))
    if n<3:return []
    g=list(game[:n]);v=list(motion[:n])
    def quantile(values,q):
        ordered=sorted(values)
        return ordered[min(len(ordered)-1,max(0,int((len(ordered)-1)*q)))] if ordered else 0.0
    g_hi=max(.24,quantile(g,.72));v_hi=max(.24,quantile(v,.72))
    g_lo=max(.10,quantile(g,.42));v_lo=max(.10,quantile(v,.42))
    joint=[.58*min(a,b)+.21*(a+b) for a,b in zip(g,v)]
    active=[]
    for a,b,j in zip(g,v,joint):
        corroborated=(a>=g_hi and b>=v_lo) or (b>=v_hi and a>=g_lo)
        active.append(bool(corroborated or (j>=.48 and max(a,b)>=.62)))
    prefix=[0.];weighted=[0.];counts=[0]
    for j,on in zip(joint,active):
        prefix.append(prefix[-1]+j);weighted.append(weighted[-1]+(j if on else 0));counts.append(counts[-1]+int(on))
    groups=[];hits=[]
    for i,yes in enumerate(active):
        if i%1024==0:check()
        if not yes:continue
        if hits and i-hits[-1]>5:
            groups.append(hits);hits=[]
        hits.append(i)
    if hits:groups.append(hits)
    out=[]
    for times in groups:
        check();a,b=times[0],times[-1]+1;span=b-a
        if len(times)<3 or len(times)/span<.38:continue
        avg=(weighted[b]-weighted[a])/max(1,len(times))
        lo,hi=max(0,a-25),min(n,b+25);surrounding=hi-lo-span
        background=(prefix[hi]-prefix[lo]-prefix[b]+prefix[a])/surrounding if surrounding>0 else avg
        contrast=max(0.0,avg-background)
        # A long, continuously active match segment is not automatically a
        # highlight; require local contrast or a meaningful joint level.
        if contrast<.055 and avg<.58:continue
        width=min(span,max(1,round(target*.78)));mid=(a+b-width)/2
        best=a;best_key=None
        for candidate in range(a,b-width+1):
            if (candidate-a)%1024==0:check()
            finish=candidate+width
            key=(round((weighted[finish]-weighted[candidate])+.12*(counts[finish]-counts[candidate]),9),-abs(candidate-mid),-candidate)
            if best_key is None or key>best_key:best,best_key=candidate,key
        finish=best+width
        local=[i for i in times if best<=i<finish]
        anchor=max(local or times,key=lambda i:(sum(joint[max(a,i-1):min(b,i+2)])/len(joint[max(a,i-1):min(b,i+2)]),-abs(i-(best+finish-1)/2)))
        strength=min(1.,.50*avg+.30*min(1,contrast/.45)+.20*min(1,len(times)/7))
        out.append({"time":min(duration-1e-6,anchor+.5),"start":float(a),"end":min(duration,float(b)),"focus_start":float(best),"focus_end":min(duration,float(finish)),"active_seconds":len(times),"strength":round(strength,4),"label":"Совместная игровая активность (широкий поиск)","contrast":round(contrast,4),"thresholds":{"game_high":round(g_hi,4),"motion_high":round(v_hi,4),"game_low":round(g_lo,4),"motion_low":round(v_lo,4)}})
    return sorted(sorted(out,key=lambda h:(-h["strength"],h["time"]))[:limit],key=lambda h:h["time"])


def context_bounds(hit,duration,before=7.,after=10.,max_clip=0):
    """Keep the complete detected joint-activity span plus lead-in/aftermath.

    This is intentionally separate from the best-focus window: a Dota fight
    may last much longer than the 1-second analysis bins. If the user set an
    explicit maximum, preserve the focus and trim around its centre.
    """
    import math
    if not isinstance(hit,dict):raise ValueError("Некорректный игровой эпизод")
    a=float(hit.get("start",0));b=float(hit.get("end",0))
    if not (math.isfinite(a) and math.isfinite(b) and math.isfinite(duration) and 0<=a<b<=duration+1e-6):
        raise ValueError("Некорректные границы игрового эпизода")
    start=max(0.,a-max(0.,before));end=min(duration,b+max(0.,after))
    if max_clip and end-start>max_clip:
        focus_a=float(hit.get("focus_start",a));focus_b=float(hit.get("focus_end",b))
        focus_a=max(a,min(b,focus_a));focus_b=max(focus_a,min(b,focus_b))
        width=min(float(max_clip),duration)
        centre=(focus_a+focus_b)/2
        start=max(0.,min(duration-width,centre-width*.5));end=start+width
    return round(start,2),round(end,2)

def aftermath(hit,reactions,seconds=5):
    """Associate an independent mic burst during the final focus or shortly
    after a joint episode. This is temporal proximity, not causation/humor.
    Never pair a reaction beyond the focus of a long truncated episode.
    """
    a=hit["focus_start"];b=hit["focus_end"]
    # Don't attribute every reaction during a long fight to its best window.
    candidates=[r for r in reactions if a<=r["time"]<=b+seconds and r["start"]<b+seconds and r["end"]>a]
    return max(candidates,key=lambda r:(r["strength"],-abs(r["time"]-b),-r["time"]),default=None)

def acoustic(levels,duration,rate=ACOUSTIC_RATE,limit=120,check=lambda:None):
    """Find repeated or sustained unusually loud microphone bursts.
    Volume envelopes alone cannot distinguish laughter, excited speech, or other noise.
    """
    if rate<4 or not levels:return []
    n=min(len(levels),math.ceil(duration*rate))
    if n<rate*2:return []
    levels=levels[:n];ordered=sorted(levels)
    floor=ordered[int((n-1)*.20)]
    out=[];window=rate*3;hop=max(1,rate//2)
    for a in range(0,n-rate*2+1,hop):
        if a%(hop*128)==0:check()
        b=min(n,a+window);part=levels[a:b]
        prev=levels[max(0,a-12*rate):a]
        base=median(prev) if len(prev)>=rate*2 else floor
        threshold=max(-42.,base+10)
        loud=[x>=threshold for x in part]
        duty=sum(loud)/len(loud)
        if not .12<=duty<=.78:continue
        runs=[];start=None
        for i,on in enumerate(loud+[False]):
            if on and start is None:start=i
            if not on and start is not None:
                if i-start>=max(2,rate//6):runs.append((start,i))
                start=None
        peak=max(part);contrast=peak-base
        if contrast<14 or not runs:continue
        repeated=2<=len(runs)<=7 and sum(y-x for x,y in runs)>=rate*.6
        sustained=len(runs)==1 and rate*.75<=runs[0][1]-runs[0][0]<=rate*2 and contrast>=20 and runs[0][0]>=rate*.25
        if not (repeated or sustained):continue
        first,last=runs[0][0],runs[-1][1]
        anchor=(a+max(range(first,last),key=lambda i:part[i])+.5)/rate
        strength=min(.95,.40+.25*min(1,contrast/35)+(.22 if repeated else .08)+.08*min(1,duty/.5))
        hit={"time":min(duration-1e-6,anchor),"start":(a+first)/rate,"end":min(duration,(a+last)/rate),"strength":round(strength,4),"label":"Повторяющиеся всплески микрофона" if repeated else "Резкая длительная реакция микрофона","contrast_db":round(contrast,2)}
        if out and hit["start"]-out[-1]["end"]<1.5:
            if hit["strength"]>out[-1]["strength"]:out[-1]=hit
        else:out.append(hit)
    return sorted(sorted(out,key=lambda h:(-h["strength"],h["time"]))[:limit],key=lambda h:h["time"])
