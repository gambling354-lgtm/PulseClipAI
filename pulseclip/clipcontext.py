"""Non-destructive boundary refinement using measured spans and speech timestamps."""
from __future__ import annotations
from bisect import bisect_left,bisect_right
import math

class SpeechIndex:
    def __init__(self,segments):
        self.rows=sorted(segments,key=lambda r:r["start"])
        self.starts=[r["start"] for r in self.rows];self.ends=[];latest=-math.inf
        for r in self.rows:
            latest=max(latest,r["end"]);self.ends.append(latest)
    def query(self,start,end):
        lo=bisect_right(self.ends,start);hi=bisect_left(self.starts,end)
        return [r for r in self.rows[lo:hi] if r["end"]>start]

def reaction_span(index,at,limit):
    """Expand a timestamp to adjacent short-gap phrases; not semantic joke recognition."""
    vicinity=index.query(at-3,at+3)
    if not vicinity:return None
    r=min(vicinity,key=lambda x:(max(x["start"]-at,at-x["end"],0),abs((x["start"]+x["end"])/2-at)))
    if max(r["start"]-at,at-r["end"],0)>1:return None
    a,b=r["start"],r["end"]
    # Context includes adjacent speech with <=1.0 sec silence if within the bounded budget.
    for _ in range(3):
        before=index.query(a-1.05,a+.001)
        after=index.query(b-.001,b+1.05)
        newa=min([a]+[x["start"] for x in before if x["end"]>=a-1])
        newb=max([b]+[x["end"] for x in after if x["start"]<=b+1])
        if newb-newa<=limit:a,b=newa,newb
        else:break
    return (a,b,1.3)

def refine(anchor,base,target,duration,index,spans=(),max_clip=0):
    """Choose a near-original window with more observed event coverage and fewer speech cuts.
    Hard source/duration bounds, deterministic grid plus real segment/word edges.
    Does not rewrite subtitles or claim semantic understanding.
    """
    cap=min(duration,target*1.35,max_clip if max_clip else duration)
    if not all(math.isfinite(x) for x in (anchor,*base,target,duration,cap)) or cap<=0:raise ValueError("Некорректные границы контекста")
    d=math.floor(duration*100+1e-7);c=min(d,max(1,math.floor(cap*100+1e-7)))
    if d<1:return (0.,duration,{"context_adjusted":False,"context_cuts_before":0,"context_cuts_after":0,"context_coverage":1.})
    at=max(0,min(d,round(anchor*100)))
    a0=max(0,min(d-1,round(base[0]*100)));b0=min(d,max(a0+1,round(base[1]*100)))
    length=min(c,b0-a0);minimum=min(c,max(1,round(min(target*.65,length/100)*100)))
    if b0-a0>c or not a0<=at<=b0:
        a0=max(0,min(d-length,at-length//2));b0=a0+length
    valid=[(max(0.,a),min(duration,b),w) for a,b,w in spans if all(math.isfinite(x) for x in (a,b,w)) and b>a and w>0 and b>0 and a<duration]
    radius=min(6.,max(2.,target*.25));lo=max(0,a0/100-radius);hi=min(duration,b0/100+radius)
    speech=index.query(lo-1,hi+1)
    if not speech and not valid:return a0/100,b0/100,{"context_adjusted":False,"context_cuts_before":0,"context_cuts_after":0,"context_coverage":1.}
    def q(t):return max(0,min(d,round(t*100)))
    starts={a0,0 if a0<radius*100 else a0,max(0,at-c)}
    ends={b0,d if d-b0<radius*100 else b0,min(d,at+c)}
    step=50
    for offset in range(-int(radius*100),int(radius*100)+1,step):
        starts.add(max(0,min(d,a0+offset)));ends.add(max(0,min(d,b0+offset)))
    # Real speech boundaries and candidate event boundaries, with a little breathing room.
    for r in speech:
        for t in (r["start"],r["end"]):
            if abs(t-a0/100)<=radius+1:starts.update((q(t),q(t-.20)))
            if abs(t-b0/100)<=radius+1:ends.update((q(t),q(t+.20)))
        # Word-level edges only near baseline boundaries (bounded candidate set).
        for w in r.get("words",[]):
            if abs(w["start"]-a0/100)<=1:starts.add(q(w["start"]))
            if abs(w["end"]-b0/100)<=1:ends.add(q(w["end"]))
    for a,b,_ in valid:
        starts.update((q(a),q(a-.7),q(b)-c));ends.update((q(b),q(b+.7),q(a)+c))
    starts={max(0,min(d,x)) for x in starts if x<=at}
    ends={max(0,min(d,x)) for x in ends if x>=at}
    # Ensure full-cap alternative for protected intervals can be considered.
    starts.update(max(0,b-c) for b in list(ends) if max(0,b-c)<=at)
    ends.update(min(d,a+c) for a in list(starts) if min(d,a+c)>=at)
    def cut(t):
        t=t/100
        return sum(1+int(any(w["start"]+.025<t<w["end"]-.025 for w in r.get("words",[]))) for r in speech if r["start"]+.035<t<r["end"]-.035)
    cuts={x:cut(x) for x in starts|ends}
    def coverage(a,b):
        if not valid:return 1.
        a,b=a/100,b/100
        return sum(w*max(0,min(b,y)-max(a,x))/max(.01,y-x) for x,y,w in valid)/sum(w for x,y,w in valid)
    def merit(a,b):
        cover=coverage(a,b)
        movement=(abs(a-a0)+abs(b-b0))/100
        return (round(8*cover-2.8*(cuts[a]+cuts[b])-.17*movement-.035*abs((b-a)-length)/100,8),-movement,-a)
    best=(a0,b0);value=merit(*best)
    for a in starts:
        for b in ends:
            if not minimum<=b-a<=c or not a<=at<=b:continue
            val=merit(a,b)
            if val>value:best=(a,b);value=val
    a,b=best
    return a/100,b/100,{"context_adjusted":best!=(a0,b0),"context_cuts_before":cuts[a0]+cuts[b0],"context_cuts_after":cuts[a]+cuts[b],"context_coverage":round(coverage(a,b),4)}
