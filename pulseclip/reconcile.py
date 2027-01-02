"""Conservative source-time review migration between analysis passes.

The current detector remains authoritative for event counts. Old user edits
never become new evidence solely because their padded windows overlap.
"""
from __future__ import annotations

import math
from copy import deepcopy
from . import studio_pro, clipedit


def edited(c):
    return bool(c.manual or c.bounds_edited or c.captions_edited or c.title_edited or c.framing_edited)


def reviewed(c):
    return edited(c) or c.favorite or c.rating in (-1,1)


def _number(x):
    try:
        n=float(x)
        return n if math.isfinite(n) else None
    except (ValueError,TypeError,OverflowError):return None


def _span(c):
    d=c.score_details
    if d.get("participation_candidate"):
        a,b=d["participation_span"];return a,max(a+.001,b)
    keys=("voice_start","voice_end") if d.get("voice_reaction") else ("low_at","recovered_at") if d.get("hp_recovery") else ("combat_focus_start","combat_focus_end") if d.get("combat_points",0)>=5 else None
    if keys:
        a,b=(_number(d.get(k)) for k in keys)
        if a is not None and b is not None and a<b:return a,b
    return None


def _kills(c):
    d=c.score_details;times=d.get("times",[]);counts=d.get("event_counts",[])
    if not isinstance(times,list) or not isinstance(counts,list):return None
    if not counts and len(times)==d.get("player_kills"):counts=[1]*len(times)
    if not counts and len(times)==1:counts=[d.get("player_kills")]
    if not times or len(times)!=len(counts):return None
    if any(type(n) is not int or n<=0 for n in counts) or sum(counts)!=d.get("player_kills"):return None
    ts=[_number(t) for t in times]
    if any(t is None for t in ts):return None
    return sorted(zip(ts,counts))


def _iou(a,b,c,d):
    return max(0,min(b,d)-max(a,c))/max(.001,max(b,d)-min(a,c))


def quality(old,new):
    """0 = not a safe match. Scores are matching heuristics, not probabilities."""
    a,b=old.start,old.end;c,d=new.start,new.end
    if not all(math.isfinite(x) for x in (a,b,c,d)):return 0.
    if min(b,d)<=max(a,c):return 0.
    old_kind,new_kind=studio_pro.bucket(old),studio_pro.bucket(new)
    exact=abs(a-c)<.05 and abs(b-d)<.05
    if old_kind=="kill" or new_kind=="kill":
        if old_kind!=new_kind:return 0.
        x,y=_kills(old),_kills(new)
        if x is None or y is None:return 0.
        if len(x)!=len(y) or any(m!=n for (_,m),(_,n) in zip(x,y)):return 0.
        gap=max(abs(t-u) for (t,_),(u,_) in zip(x,y))
        # Never spread a rating across a newly merged or split series.
        return 10-gap if gap<=2 else 0.
    if old.score_details.get("participation_candidate") or new.score_details.get("participation_candidate"):
        if not (old.score_details.get("participation_candidate") and new.score_details.get("participation_candidate")):return 0.
        x=old.score_details.get("participation_events",[]);y=new.score_details.get("participation_events",[])
        if not x or len(x)!=len(y):return 0.
        if any((a["kind"],a["count"])!=(b["kind"],b["count"]) for a,b in zip(x,y)):return 0.
        gap=max(abs(a["time"]-b["time"]) for a,b in zip(x,y))
        return 9-gap if gap<=2 else 0.
    if old_kind.startswith("voice") and new_kind.startswith("voice"):
        # Same reaction may be attributed to the other audio track after
        # deduplication. Use measured speech spans and close anchors, not padding.
        s,t=_span(old),_span(new);x,y=_number(old.anchor),_number(new.anchor)
        if not s or not t or x is None or y is None:return 0.
        gap=abs(x-y);intersection=max(0,min(s[1],t[1])-max(s[0],t[0]))
        cover=intersection/max(.001,min(s[1]-s[0],t[1]-t[0]))
        return 7-gap+cover if gap<=1.5 and cover>=.55 else 0.
    if old_kind!=new_kind:return 0.
    if old_kind in ("hp","combat"):
        s,t=_span(old),_span(new)
        if not s or not t:return 0.
        x,y=_number(old.anchor),_number(new.anchor)
        if x is None or y is None:return 0.
        tolerance=3 if old_kind=="hp" else 4
        gap=abs(x-y);overlap=_iou(*s,*t)
        return 5+overlap-gap/4 if gap<=tolerance and overlap>=.55 else 0.
    # An unanchored manual clip must not silently become an automatic event,
    # even if it happens to have exactly the same video bounds.
    x,y=_number(old.anchor),_number(new.anchor)
    if x is None or y is None:return 0.
    gap=abs(x-y)
    return 3+_iou(a,b,c,d)-gap if gap<=1 and (exact or _iou(a,b,c,d)>=.75) else 0.


def _contains_current(old,new,duration):
    if not 0<=old.start<old.end<=duration:return False
    # Never label a hand-trimmed clip with evidence outside its boundaries.
    details=new.score_details
    spans=list(details.get("combat_evidence_spans",[]))+list(details.get("hp_evidence_spans",[]))
    if details.get("participation_span"):spans.append(details["participation_span"])
    if details.get("dialogue_setup"):spans.append(details["dialogue_setup"])
    spans += [(v["start"],v["end"]) for v in details.get("voice_events",[])]
    if any(not (old.start<=a<=b<=old.end) for a,b in spans):return False
    if details.get("has_hp_candidate") and not details.get("hp_evidence_spans") and not (old.start<=new.start and old.end>=new.end):return False
    if new.score_details.get("player_kills"):
        pairs=_kills(new)
        return bool(pairs and all(old.start<=t<=old.end for t,n in pairs))
    s=_span(new)
    if s:return old.start<=s[0] and old.end>=s[1]
    t=_number(new.anchor)
    return t is not None and old.start<=t<=old.end


def _transfer(old,new,duration):
    """Return updated fresh clip, or None when intentional cuts exclude the event."""
    keep_bounds=old.manual or old.bounds_edited or old.captions_edited or old.framing_edited
    if keep_bounds and not _contains_current(old,new,duration):return None
    out=deepcopy(new)
    out.rating=old.rating;out.favorite=old.favorite
    if keep_bounds:
        out.start,out.end=old.start,old.end
        out.manual=old.manual;out.bounds_edited=old.bounds_edited or (old.start,old.end)!=(new.start,new.end)
        out.segments=clipedit.slice_segments(out.segments,out.start,out.end)
        out.transcript=" ".join(x["text"] for x in out.segments)
    if old.captions_edited:
        out.segments=deepcopy(old.segments);out.transcript=old.transcript;out.captions_edited=True
    if old.framing_edited:out.framing=deepcopy(old.framing);out.framing_edited=True
    if old.title_edited:out.title=old.title;out.title_edited=True
    out.score_details["review_restored"]=True
    out.score_details["review_previous_bounds"]=[old.start,old.end]
    if keep_bounds:out.reasons.insert(0,"Сохранены пользовательские границы и правки; сведения о событии обновлены")
    elif old.rating or old.favorite:out.reasons.insert(0,"Сохранена прежняя оценка этого события")
    return out


def restore(fresh,previous,duration):
    """One-to-one mutual-best matching before preserving unmatched user work.

    Ambiguous matches are left as separate saved review/edit rows, excluded
    from the *current* kill/candidate counts; no fresh event is deleted.
    """
    result=list(fresh)
    old=[c for c in previous if reviewed(c) and 0<=c.start<c.end<=duration]
    options={};reverse={}
    for i,c in enumerate(old):
        pairs=[]
        for j,n in enumerate(fresh):
            q=quality(c,n)
            if q>0:pairs.append((q,j));reverse.setdefault(j,[]).append((q,i))
        options[i]=sorted(pairs,reverse=True)
    matched=set();restored=0
    for i,c in enumerate(old):
        candidates=options[i]
        if not candidates:continue
        q,j=candidates[0];rev=sorted(reverse[j],reverse=True)
        if rev[0][1]!=i:continue
        if len(candidates)>1 and q-candidates[1][0]<.15:continue
        if len(rev)>1 and q-rev[1][0]<.15:continue
        moved=_transfer(c,fresh[j],duration)
        if moved is None:continue
        result[j]=moved;matched.add(i);restored+=1
    preserved=0
    for i,c in enumerate(old):
        if i in matched:continue
        saved=deepcopy(c);saved.category="Сохранённая правка" if edited(c) else "Сохранённая оценка"
        saved.score_details["preserved_edit"]=True
        saved.score_details["preserved_review"]=not edited(c)
        result.append(saved);preserved+=1
    return sorted(result,key=lambda c:(c.start,c.end)),{"restored":restored,"preserved":preserved}
