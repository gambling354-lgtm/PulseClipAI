"""Interpretable candidate scoring and globally optimized whole-clip selection."""
from __future__ import annotations
from bisect import bisect_left,bisect_right,insort
from . import ranking
PRIORITY={"Ручная метка","Событие матча"}
def smart_evidence(game,mic,motion,n,profile,preferences=None):
    """Combine absolute activity with local contrast, corroboration and persistence.
    Scores are heuristic and not probabilities or verified game events.
    """
    base=ranking.evidence(game,mic,motion,n,profile,preferences)
    prefix=[0.]
    for row in base:prefix.append(prefix[-1]+row[0])
    rows=[];details=[]
    for i,(signal,t,g,m,v) in enumerate(base):
        a,b=max(0,i-30),min(n,i+31)
        baseline=(prefix[b]-prefix[a])/max(1,b-a)
        prominence=max(0,signal-baseline)
        active=sorted((x for x,arr in zip((g,m,v),(game,mic,motion)) if arr),reverse=True)
        agreement=active[1] if len(active)>=2 else 0
        lo,hi=max(0,i-2),min(n,i+3)
        neighbors=[base[j][0] for j in range(lo,hi) if j!=i]
        persistence=sum(neighbors)/len(neighbors) if neighbors else signal
        raw=.74*signal+.14*prominence+.12*agreement
        # In Dota mode, strong evidence from one independent channel must not
        # disappear merely because the game is quiet or the camera is static.
        # This raises recall; it is deliberately not represented as confidence.
        single_channel=max(g,v) if profile=="dota" else 0.0
        single_bonus=max(0.0,.48*single_channel-raw) if single_channel>=.28 else 0.0
        raw+=single_bonus
        penalty=.10*raw if signal>.25 and persistence<signal*.20 and agreement<.08 and single_channel<.45 else 0.
        score=max(0,min(1,raw-penalty))
        rows.append((score,t,g,m,v))
        details.append({"absolute":round(signal,4),"local_contrast":round(prominence,4),"agreement":round(agreement,4),"persistence":round(persistence,4),"single_channel_recall":round(single_bonus,4),"isolated_penalty":round(penalty*100,2)})
    return rows,details
def smart_peaks(rows,length,count,threshold,profile="balanced"):
    """High-recall non-maximum suppression over score and independent cues.

    Candidate generation is intentionally broader than final selection. The
    interval scheduler later removes overlapping clips, so early aggressive
    suppression here used to discard distinct nearby events before they could
    be evaluated. Dota mode also admits a strong game/motion-only local peak.
    """
    if not rows:return []
    if profile!="dota":
        # Preserve the established conservative behaviour for the other profiles.
        spacing=max(3,length*.30);limit=min(600,max(count*6,18))
        times=[];result=[]
        for row in sorted(rows,key=lambda x:(-x[0],x[1])):
            if row[0]<threshold:break
            t=row[1];i=bisect_left(times,t)
            if (i and t-times[i-1]<spacing) or (i<len(times) and times[i]-t<spacing):continue
            times.insert(i,t);result.append(row)
            if len(result)>=limit:break
        return result
    spacing=max(3.0,length*.12)
    limit=min(1000,max(count*14,60)) if profile=="dota" else min(800,max(count*10,36))
    values=[max(0.0,float(r[0])) for r in rows]
    candidates=[]
    radius=2
    for i,row in enumerate(rows):
        score,t,g,m,v=row
        lo=max(0,i-radius);hi=min(len(rows),i+radius+1)
        local=max(values[lo:hi],default=0.0)
        score_peak=score>=threshold and score>=local-1e-9
        channel=max(g,v) if profile=="dota" else 0.0
        channel_peak=(channel>=.34 and channel>=max((max(rows[j][2],rows[j][4]) for j in range(lo,hi) if j!=i),default=0.0)-1e-9)
        if score_peak or channel_peak:
            # Keep original score for ranking; channel-only candidates are
            # allowed into the review pool but are not given fake score points.
            candidates.append(row)
    if not candidates:
        candidates=sorted(rows,key=lambda x:(-x[0],x[1]))[:limit]
    # Sort score-first, but keep a temporal tie-break so repeated plateaus do
    # not favour the first arbitrary second.
    candidates.sort(key=lambda x:(-x[0],x[1]))
    times=[];result=[]
    for row in candidates:
        t=row[1];i=bisect_left(times,t)
        if (i and t-times[i-1]<spacing) or (i<len(times) and times[i]-t<spacing):continue
        times.insert(i,t);result.append(row)
        if len(result)>=limit:break
    return result
def choose(clips,count,min_score=0,mode="smart"):
    """Return selected indices and a reason for every candidate.
    Smart: exact weighted interval scheduling with cardinality limit; no overlaps.
    Explicit imported markers have lexicographic priority over automatic clips.
    """
    allowed=[i for i,c in enumerate(clips) if c.score>=min_score or c.category in PRIORITY]
    allowed_set=set(allowed)
    if mode=="legacy":
        chosen=[]
        for i in sorted(allowed,key=lambda i:(clips[i].category in PRIORITY,clips[i].score),reverse=True):
            c=clips[i]
            if all(min(c.end,clips[j].end)-max(c.start,clips[j].start)<min(c.end-c.start,clips[j].end-clips[j].start)*.45 for j in chosen):chosen.append(i)
            if len(chosen)>=count:break
    else:
        order=sorted(allowed,key=lambda i:(clips[i].end,clips[i].start,-clips[i].score,i))
        ends=[clips[i].end for i in order]
        predecessors=[bisect_right(ends,clips[i].start+1e-8,0,j) for j,i in enumerate(order)]
        n=len(order);kmax=min(count,n)
        # One explicit marker is worth more than the maximum entire automatic selection.
        weights=[max(1,clips[i].score)+(count*101+1 if clips[i].category in PRIORITY else 0) for i in order]
        dp=[[0]*(n+1) for _ in range(kmax+1)]
        for k in range(1,kmax+1):
            prev=dp[k-1];row=dp[k]
            for j,w in enumerate(weights,1):
                row[j]=max(row[j-1],prev[predecessors[j-1]]+w)
        chosen=[];k=kmax;j=n
        while k and j:
            if dp[k][j]==dp[k][j-1]:j-=1;continue
            i=order[j-1];chosen.append(i);j=predecessors[j-1];k-=1
        chosen.sort(key=lambda i:(clips[i].category in PRIORITY,clips[i].score,-clips[i].start),reverse=True)
    selected=set(chosen);decisions=[]
    for i,c in enumerate(clips):
        if i in selected:why="Выбран"
        elif i not in allowed_set:why="Ниже минимального балла"
        elif any(min(c.end,clips[j].end)-max(c.start,clips[j].start)>(.45*min(c.end-c.start,clips[j].end-clips[j].start)-1e-8 if mode=="legacy" else 1e-8) for j in chosen):why="Пересекается с выбранным"
        else:why="Не вошёл в лимит / оптимальную комбинацию"
        decisions.append(why)
    return chosen,decisions
def audit(clips,decisions):
    return [{"start":c.start,"end":c.end,"anchor":c.anchor,"score":c.score,"category":c.category,"reasons":c.reasons,"signals":c.signals,"details":c.score_details,"decision":d} for c,d in zip(clips,decisions)]

def context_bounds(anchor,target,duration,rows,adaptive,max_clip=0):
    """Variable windows around a contiguous local burst; keep the anchor inside.
    Fixed-length mode remains identical to the classic bounds.
    """
    import math
    if not adaptive:return ranking.choose_bounds(anchor,target,duration,rows,False,max_clip)
    target=min(target,duration,max_clip if max_clip else duration)
    cap=min(duration,target*1.60,max_clip if max_clip else duration)
    # Previous 65% floor produced ~19.5 s clips for a 30 s target even
    # when the event itself was not short. Keep nearly the requested context.
    minimum=min(target,max(6.,target*.90))
    t=max(0,min(duration,anchor));center=max(0,min(len(rows)-1,int(t)))
    if not rows:return ranking.choose_bounds(t,target,duration,rows,True,max_clip)
    # Anchor can be independently detected (OCR/voice/marker) in a quiet second.
    peak=max((rows[i][0] for i in range(max(0,center-2),min(len(rows),center+3))),default=0)
    threshold=max(.10,peak*.40)
    left=right=center
    for direction in (-1,1):
        gap=0;last=center
        limit=max(1,int(target*(.48 if direction<0 else .60)))
        for step in range(1,limit+1):
            i=center+step*direction
            if not 0<=i<len(rows):break
            if rows[i][0]>=threshold:last=i;gap=0
            else:
                gap+=1
                if gap>2:break
        if direction<0:left=last
        else:right=last
    start=max(0,min(t,float(left))-min(3.,target*.28))
    end=min(duration,max(t,float(right)+1)+min(4.,target*.32))
    length=max(minimum,min(cap,end-start))
    # Preserve lead-in where available, shift near source boundaries.
    start=max(0,min(start,duration-length))
    end=start+length
    if t>end:
        start=max(0,min(duration-length,t-length*.58));end=start+length
    if t<start:start=max(0,min(t,duration-length));end=start+length
    # Round inward at source end, preserving the public max length to centisecond precision.
    return round(start,2),round(end,2)
