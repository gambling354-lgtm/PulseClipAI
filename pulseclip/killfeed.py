"""Visual activity detector for the Dota 2 top-right kill-feed region.

This does NOT read player names or prove that a kill happened. It detects
short changes in the configured HUD region and emits review candidates.
Precise player kills still require parsed match/replay event data.
"""
from __future__ import annotations
from statistics import median
import math

def detect(levels, duration, *, min_change=2.0, merge_gap=6.0, limit=600):
    if not math.isfinite(float(duration)) or duration <= 0 or not levels:
        return []
    n=min(len(levels),max(0,math.ceil(duration)))
    vals=[]
    for value in levels[:n]:
        try:x=float(value)
        except (TypeError,ValueError):continue
        vals.append(x if math.isfinite(x) and x>=0 else 0.)
    if len(vals)<3:return []
    baseline=median(vals)
    deviations=[abs(x-baseline) for x in vals]
    mad=median(deviations)
    ordered=sorted(vals)
    p90=ordered[min(len(ordered)-1,int((len(ordered)-1)*.90))]
    threshold=max(float(min_change),baseline+max(1.0,3.0*mad),baseline+(p90-baseline)*.32)
    active=[i for i,x in enumerate(vals) if x>=threshold and x>baseline+1e-6]
    groups=[]
    for t in active:
        if groups and t-groups[-1][-1] <= max(1,int(merge_gap)):
            groups[-1].append(t)
        else:groups.append([t])
    out=[]
    for group in groups:
        peak=max(group,key=lambda i:(vals[i],-i))
        strength=min(1.,max(.15,(vals[peak]-baseline)/max(4.,p90-baseline,threshold-baseline)))
        out.append({"time":float(peak),"start":float(group[0]),"end":min(float(duration),float(group[-1]+1)),"strength":round(strength,4),"change":round(vals[peak],4),"baseline":round(baseline,4),"label":"Изменение в зоне kill feed (возможное событие)"})
    return sorted(out,key=lambda x:(-x["strength"],x["time"]))[:limit]
