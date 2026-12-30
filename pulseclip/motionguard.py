"""Conservative suppression of global camera shifts and uniform lighting changes.

The result is a signal correction, not object recognition or game semantics.
NumPy accelerates bounded image alignment; callers retain the original score
if unavailable or if the alignment is not strongly supported.
"""
from __future__ import annotations
import math
from statistics import median
from . import features
try:import numpy as np
except ImportError:np=None

def available():return np is not None

def measure(previous,current,w=64,h=36):
    raw=features.frame_change(previous,current,w,h)
    result={"raw":float(raw),"corrected":float(raw),"camera":False,"flash":False}
    if previous is None or not available() or raw<2:return result
    def arr(x):
        return (np.frombuffer(x,dtype=np.uint8) if isinstance(x,(bytes,bytearray,memoryview)) else np.asarray(x)).astype(np.int16).reshape(h,w)
    a,b=arr(previous),arr(current)
    # Interior excludes much of the HUD/minimap. A common shift is measured
    # only in the same valid interior, never against wrapped image borders.
    if w<24 or h<20:return result
    y0,y1=6,h-7;x0,x1=7,w-7
    target=b[y0:y1:2,x0:x1:2];base=a[y0:y1:2,x0:x1:2]
    delta=target-base
    # Correct uniform exposure changes only with strong agreement.
    offset=float(np.median(delta))
    flash=abs(offset)>=14 and float(np.mean(np.abs(delta-offset)<=12))>=.80
    offset=int(round(offset)) if flash else 0
    reference=target-offset
    dif=np.abs(reference-base)
    zero=float(np.mean(np.minimum(dif,48)))
    best=(zero,0,0)
    if zero>=4 and float(np.std(base))>=7:
        for dy in range(-3,4):
            for dx in range(-4,5):
                if not dx and not dy:continue
                other=a[y0-dy:y1-dy:2,x0-dx:x1-dx:2]
                val=float(np.mean(np.minimum(np.abs(reference-other),48)))+.30*(abs(dx)+abs(dy))
                if val<best[0]:best=(val,dx,dy)
    camera=best[0]<=zero*.48 and zero-best[0]>=3 and (best[1]!=0 or best[2]!=0)
    if not flash and not camera:return result
    dx,dy=(best[1],best[2]) if camera else (0,0)
    residual=np.abs(b[y0:y1,x0:x1]-offset-a[y0-dy:y1-dy,x0-dx:x1-dx])
    # Preserve real residual changes in the aligned image; a modest floor
    # avoids treating the geometric model as perfect.
    score=min(raw,.95*float(residual.mean())+.05*raw)
    result.update(corrected=score,camera=camera,flash=flash)
    return result

def aggregate(rows):
    if not rows:return {"raw":0.,"corrected":0.,"camera":False,"flash":False}
    def combine(k):
        vals=[x[k] for x in rows]
        return .65*max(vals)+.35*sum(vals)/len(vals)
    return {"raw":round(combine("raw"),5),"corrected":round(combine("corrected"),5),"camera":any(x["camera"] for x in rows),"flash":any(x["flash"] for x in rows)}

def valid(rows,n):
    return isinstance(rows,list) and abs(len(rows)-n)<=1 and all(isinstance(x,dict) and all(type(x.get(k)) in (int,float) and math.isfinite(x[k]) and x[k]>=0 for k in ("raw","corrected")) and x["corrected"]<=x["raw"]+1e-5 and all(type(x.get(k)) is bool for k in ("camera","flash")) for x in rows)

def correct(rows):
    """Residual baseline, with the original dynamic range as a lower bound.

    Normalizing raw motion before correction can erase real action when camera
    motion occupies more than half of a recording.
    """
    if not rows:return []
    raw=sorted(x["raw"] for x in rows)
    corrected=sorted(x["corrected"] for x in rows)
    index=int((len(rows)-1)*.95)
    baseline=median(corrected)
    spread=max(8.,raw[index]-median(raw),corrected[index]-baseline)
    return [min(1.,max(0.,(row["corrected"]-baseline)/spread)) for row in rows]
