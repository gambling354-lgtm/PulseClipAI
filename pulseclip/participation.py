"""Conservative local-player participation evidence from OCR or synchronized GSI.
Assists/deaths are never counted as kills and do not prove a teamfight.
"""
from __future__ import annotations
import math
from . import core

class Tracker:
    """Three identical observations of a whole KDA tuple, tolerate one missing frame.
    Large jumps or decreases only establish a new baseline after six samples.
    At most four seconds of localization uncertainty. Independent of the
    permissive kill tracker; never modifies kill counts.
    """
    def __init__(self,step):
        self.step=step;self.baseline=None;self.last=None;self.candidate=None
        self.n=0;self.first=None;self.previous=None;self.events=[];self.missing=0
    def observe(self,t,value):
        if self.previous is not None and t-self.previous>self.step*1.1:
            self.candidate=None;self.n=0;self.missing=0
        self.previous=t
        if value is None:
            if self.candidate is not None and not self.missing:self.missing=1
            else:self.candidate=None;self.n=0;self.missing=0
            return
        value=tuple(value)
        if value==self.baseline:
            self.last=t;self.candidate=None;self.n=0;return
        if value==self.candidate:self.n+=1
        else:self.candidate=value;self.n=1;self.first=t;self.missing=0
        if self.n<3:return
        if self.baseline is not None:
            k,d,a=(x-y for x,y in zip(value,self.baseline))
            plausible=0<=k<=5 and 0<=d<=1 and 0<=a<=3
            if not plausible and self.n<6:return
            gap=self.first-self.last
            if plausible and 0<gap<=4.:
                for kind,count in (("assist",a),("death",d)):
                    if count:self.events.append({"kind":kind,"time":self.first,"count":count,"uncertainty":max(self.step,gap),"source":"OCR K/D/A"})
        self.baseline=value;self.last=t;self.candidate=None;self.n=0

def validate(rows,duration):
    if not isinstance(rows,list):return []
    out=[];seen=set()
    for r in rows[:5000]:
        try:
            t,u=r["time"],r["uncertainty"];kind=r["kind"];n=r["count"];source=r["source"]
            if type(t) not in (int,float) or type(u) not in (int,float) or not math.isfinite(t) or not math.isfinite(u):continue
            if kind not in ("assist","death") or type(n) is not int or not 1<=n<=(3 if kind=="assist" else 1):continue
            if source not in ("OCR K/D/A","Dota GSI + OBS") or not 0<=t<duration or not 0<=u<=4:continue
            key=(kind,t)
            if key in seen:continue
            seen.add(key);out.append(dict(kind=kind,time=t,count=n,uncertainty=u,source=source))
        except (KeyError,TypeError,ValueError):continue
    return sorted(out,key=lambda r:(r["time"],r["kind"]))

def span(rows):
    return min(r["time"]-r["uncertainty"] for r in rows),max(r["time"] for r in rows)

def decorate(c,rows):
    d=c.score_details
    all_rows=sorted(d.get("participation_events",[])+rows,key=lambda r:r["time"])
    d["participation_events"]=all_rows
    d["player_assists"]=sum(r["count"] for r in all_rows if r["kind"]=="assist")
    d["player_deaths"]=sum(r["count"] for r in all_rows if r["kind"]=="death")
    a,b=span(all_rows);d["participation_span"]=[max(0,a),b]
    d["participation_sources"]=list(dict.fromkeys(r["source"] for r in all_rows))
    c.reasons=[r for r in c.reasons if not r.startswith("Участие по K/D/A:")]
    c.reasons.insert(1,f"Участие по K/D/A: +{d['player_assists']} помощи, +{d['player_deaths']} смертей • {', '.join(d['participation_sources'])}; не доказательство тимфайта")

def plan(exact,rows,episodes,duration,limit=8,cap=120,personalize=lambda x:x):
    from . import highlight_plan as h
    from copy import deepcopy
    rows=validate(rows,duration);chosen=deepcopy(exact);remaining=[]
    hits=h._combat_hits(episodes,duration)
    # Link only to a real kill or observed combat, not arbitrary pre/post padding.
    for r in rows:
        t=r["time"];a=max(0,t-r["uncertainty"])
        nearby=sorted(((min([abs(t-k) for k in h._times(c)]+[h._distance(t,*s) for s in c.score_details.get("combat_evidence_spans",[])],default=math.inf),c) for c in chosen),key=lambda p:(p[0],p[1].start))
        linked=False
        for distance,c in nearby:
            if distance>12:break
            old=c.start,c.end
            h._expand(c,a-12,t+14,duration,cap)
            if c.start<=a and c.end>=t:
                decorate(c,[r]);linked=True;break
            c.start,c.end=old
        if not linked:remaining.append(r)
    groups=[]
    for r in remaining:
        if groups and r["time"]-groups[-1][-1]["time"]<=18 and r["time"]-groups[-1][0]["time"]<=55:groups[-1].append(r)
        else:groups.append([r])
    pool=[]
    for group in groups:
        a,b=span(group);a=max(0,a)
        assists=sum(r["count"] for r in group if r["kind"]=="assist")
        deaths=sum(r["count"] for r in group if r["kind"]=="death")
        related=[(x,y,s) for x,y,s in hits if any(r["kind"]=="assist" and h._distance(r["time"],x,y)<=3 for r in group)]
        # A lone death or assist is not inherently an interesting clip.
        if not assists or not (assists>=2 or deaths or related):continue
        lo=max(0,a-18);hi=min(duration,b+17)
        if related:
            x,y,_=max(related,key=lambda hit:hit[2])
            lo=max(0,min(lo,max(a-30,x-5)));hi=min(duration,max(hi,min(b+35,y+7)))
        c=core.Clip(lo,hi,min(94,71+6*assists+4*bool(deaths)+6*bool(related)),["Участие в драке по счётчику игрока"],category="Кандидат • участие в драке",anchor=next(r["time"] for r in group if r["kind"]=="assist"))
        decorate(c,group);c.score_details["participation_candidate"]=True
        pool.append(c)
    selected=[]
    for c in h.diverse_budget(personalize(pool),duration,limit):
        a,b=c.score_details["participation_span"]
        selected.append(h._trim_padding(c,(a,max(a+.001,b)),chosen+selected,duration))
    return sorted(chosen+selected,key=lambda c:(c.start,c.end)),len(selected)
