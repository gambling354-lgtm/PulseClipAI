"""Non-destructive Studio editing and bounded local preference ranking."""
from __future__ import annotations
from copy import deepcopy
import math
from . import core,clipedit

def merge_touching(clips,max_gap=.10):
    """Union only touching/overlapping ranges; no hidden footage across gaps.
    Multi-range cuts use the separate montage export."""
    rows=sorted(clips,key=lambda c:(c.start,c.end))
    if len(rows)<2:raise ValueError("Выберите минимум два клипа")
    end=rows[0].end
    for c in rows[1:]:
        if c.start>end+max_gap:raise ValueError("Между клипами есть пауза. Используйте «Собрать ролик», чтобы убрать её.")
        end=max(end,c.end)
    a=rows[0].start;b=end
    # Deduplicate known per-event counts by timestamp; never sum clip totals.
    times=sorted({float(t) for c in rows for t in c.score_details.get("times",[]) if isinstance(t,(int,float)) and math.isfinite(t) and a<=t<=b})
    events={};ambiguous=False
    for c in rows:
        d=c.score_details;n=d.get("player_kills",0)
        if not n:continue
        ts=d.get("times",[]);ns=d.get("event_counts",[])
        if not ns:ns=[1]*len(ts) if len(ts)==n else [n] if len(ts)==1 else []
        if not ns or len(ts)!=len(ns) or sum(ns)!=n or any(not c.start<=t<=c.end for t in ts):
            ambiguous=True;continue
        for t,k in zip(ts,ns):
            t=round(float(t),3)
            if t in events and events[t]!=k:ambiguous=True
            events[t]=k
    segs={}
    for c in rows:
        for x in clipedit.slice_segments(c.segments,a,b):
            segs[(x["start"],x["end"],x["text"])]=x
    segments=sorted(segs.values(),key=lambda x:(x["start"],x["end"]))
    first=deepcopy(rows[0]);first.start=a;first.end=b;first.manual=True;first.bounds_edited=True
    first.category="Объединённый вручную";first.score=0;first.signals=[];first.rating=0
    first.anchor=times[0] if times else None;first.score_details={"times":times,"merged_manually":True}
    if events and not ambiguous:
        ordered=sorted(events);first.score_details.update(player_kills=sum(events.values()),times=ordered,event_counts=[events[t] for t in ordered])
        first.anchor=ordered[0];first.score=min(100,82+4*sum(events.values()))
        first.reasons=["Объединено вручную; уникальные отметки личных убийств сохранены"]
    else:first.reasons=["Объединены пересекающиеся клипы; число убийств не суммируется автоматически"]
    first.segments=segments;first.transcript=" ".join(x["text"] for x in segments);first.captions_edited=any(c.captions_edited for c in rows)
    first.favorite=any(c.favorite for c in rows)
    return first

def validate_caption_rows(rows,start,end):
    """Editable captions use relative clip times; store source time."""
    if len(rows)>500:raise ValueError("Не более 500 строк на клип")
    out=[];previous=-1.
    for i,(a,b,text) in enumerate(rows,1):
        try:a=float(a);b=float(b)
        except (ValueError,TypeError):raise ValueError(f"Строка {i}: время в секундах")
        text=" ".join(str(text).replace("\x00","").split())
        if not (math.isfinite(a) and math.isfinite(b) and 0<=a<b<=end-start+.011):raise ValueError(f"Строка {i}: границы вне клипа")
        if a<previous-.001:raise ValueError(f"Строка {i}: пересечение или неверный порядок")
        if not text or len(text)>200:raise ValueError(f"Строка {i}: нужен текст до 200 символов")
        out.append({"start":round(start+a,3),"end":round(min(end,start+b),3),"text":text})
        previous=b
    return out

def bucket(c):
    d=c.score_details or {}
    if d.get("player_kills"):return "kill"
    if d.get("hp_recovery"):return "hp"
    if d.get("voice_reaction"):return "voice_mix" if "Игровая" in d.get("voice_role","") else "voice_mic"
    if d.get("participation_candidate") or d.get("combat_points",0)>=5:return "combat"
    return "activity"

def profile(history):
    """Beta-prior balancing, one rating per matching source/anchor bucket.
    Manual merges, splits and preserved edits are not training evidence."""
    counts={};seen=set()
    for path,clips in history:
        for c in clips:
            if c.rating not in (-1,1) or c.manual or (c.score_details.get("preserved_edit") and not c.score_details.get("preserved_review")):continue
            k=bucket(c)
            if k=="kill":continue
            at=c.anchor if c.anchor is not None else (c.start+c.end)/2
            key=(path,k,round(at/5))
            if key in seen:continue
            seen.add(key);pos,neg=counts.get(k,(0,0));counts[k]=(pos+(c.rating==1),neg+(c.rating==-1))
    return counts

def personalize(clips,counts):
    for c in clips:
        k=bucket(c)
        if k=="kill":continue
        pos,neg=counts.get(k,(0,0))
        if pos+neg<3:continue
        # Max +-12 ranking points; never qualify a candidate solely by learning.
        delta=round(12*(pos-neg)/(pos+neg+4))
        if not delta:continue
        c.score_details["personal_delta"]=delta
        c.score_details["base_score"]=c.score
        c.score=max(0,min(100,c.score+delta))
        c.reasons.append(f"Локальные оценки: {delta:+d} баллов ({pos} ✓ / {neg} ✕)")
    return clips

def tag_multikills(clips):
    for c in clips:
        n=c.score_details.get("player_kills",0)
        if n>=2:
            times=c.score_details.get("times",[])
            # These are clusters of kills, not verified Dota streak announcements.
            c.score_details["kill_group"]=True
            c.category=f"Серия убийств • {n}"
            c.reasons.insert(0,f"{n} личных убийств в одном эпизоде; не проверяет объявление мультикила")
    return clips

def split_clip(clip,at):
    left,right=clipedit.split(clip,at)
    d=clip.score_details
    if not d.get("player_kills"):return left,right
    times=list(d.get("times",[]));counts=d.get("event_counts",[])
    if not counts:
        counts=[1]*len(times) if len(times)==d["player_kills"] else [d["player_kills"]] if len(times)==1 else []
    # Existing recordings may lack per-event counts. Do not invent assignment.
    for c in (left,right):
        valid=len(times)==len(counts) and sum(counts)==d["player_kills"] and all(clip.start<=t<=clip.end for t in times)
        pairs=[(t,n) for t,n in zip(times,counts) if (t<at if c is left else t>=at)] if valid else []
        c.score_details={**{k:v for k,v in d.items() if k not in ("kill_group","has_voice_reaction","has_combat_candidate","has_hp_candidate")},"times":[t for t,n in pairs],"event_counts":[n for t,n in pairs],"player_kills":sum(n for t,n in pairs)}
        if c.score_details["player_kills"]>=2:c.score_details["kill_group"]=True
        c.anchor=pairs[0][0] if pairs else None
        c.score=min(100,82+4*sum(n for t,n in pairs)) if pairs else 0
        c.category="Убийства игрока" if pairs else "Ручной фрагмент"
        c.reasons=["Разделено вручную; "+(f"локализованных убийств: {sum(n for t,n in pairs)}" if valid else "исходные счётчики нельзя однозначно распределить")]
    return left,right
