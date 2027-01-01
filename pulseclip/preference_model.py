"""Small regularized local classifier for candidate ranking; no network or retraining game detectors."""
import math
import numpy as np
from .studio_pro import bucket

def scalar(v):
    try:v=float(v)
    except (ValueError,TypeError):return 0.
    return float(np.clip(v,0,1)) if math.isfinite(v) else 0.

def vector(c):
    d=c.score_details or {};k=bucket(c)
    s=list(c.signals or [])[:3];s+=(3-len(s))*[0.]
    return np.array([1., *(float(k==x) for x in ("hp","voice_mix","voice_mic","combat","activity")),
        scalar(d.get("combat_points",0)/25),scalar(d.get("acoustic_points",0)/20),
        scalar(d.get("speech_points",0)/25),scalar((c.end-c.start)/100),
        *(scalar(x) for x in s)],dtype=float)

def training_rows(history):
    seen=set();rows=[]
    for path,clips in history:
        for c in clips:
            d=c.score_details or {};k=bucket(c)
            if c.rating not in (-1,1) or c.manual or (d.get("preserved_edit") and not d.get("preserved_review")) or k=="kill":continue
            at=c.anchor if c.anchor is not None else (c.start+c.end)/2
            key=(path,k,round(at/5))
            if key in seen:continue
            seen.add(key);rows.append((vector(c),int(c.rating==1)))
    return rows

def train(history):
    rows=training_rows(history)
    if len(rows)<12 or min(sum(y for _,y in rows),sum(1-y for _,y in rows))<4:return None
    x=np.stack([r[0] for r in rows]);y=np.array([r[1] for r in rows],dtype=float)
    w=np.zeros(x.shape[1])
    # Class-balanced fit, L2 regularization prevents unstable scores on small local sets.
    weights=np.where(y==1,.5/max(y.mean(),1e-6),.5/max(1-y.mean(),1e-6))
    for _ in range(160):
        pred=1/(1+np.exp(-np.clip(x@w,-10,10)))
        grad=x.T@((pred-y)*weights)/len(y)+.12*w
        w-=.3*grad
    return {"weights":w.tolist(),"samples":len(rows)}

def apply(clips,model):
    if not model:return clips
    w=np.asarray(model["weights"],dtype=float)
    for c in clips:
        if bucket(c)=="kill":continue
        d=c.score_details
        base=int(d.get("base_score",c.score))
        prev=int(d.get("personal_delta",0));raw=float(vector(c)@w)
        model_delta=round(12*math.tanh(raw))
        delta=max(-12,min(12,round(.4*prev+.6*model_delta)))
        c.score=max(0,min(100,base+delta))
        d.update(base_score=base,personal_delta=delta,personal_model_samples=model["samples"])
        if delta:
            c.reasons.append(f"Локальная модель предпочтений: итог {delta:+d} баллов ({model['samples']} оценок)")
    return clips
