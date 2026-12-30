"""Non-destructive editing of analyzed source-time clips."""
from __future__ import annotations
from copy import deepcopy
import math

def slice_segments(segments,start,end):
    """Retain word timings in source time; clip untimed phrases to new bounds."""
    result=[]
    for seg in segments:
        a,b=max(start,seg["start"]),min(end,seg["end"])
        if b<=a:continue
        row=deepcopy(seg)
        if seg.get("words"):
            words=[]
            for w in seg["words"]:
                wa,wb=max(a,w["start"]),min(b,w["end"])
                if wb>wa:words.append({**w,"start":wa,"end":wb})
            if not words:continue
            row.update(words=words,text="".join(w["word"] for w in words).strip(),start=words[0]["start"],end=words[-1]["end"])
        else:row.update(start=a,end=b)
        if row.get("text"):result.append(row)
    return result

def split(clip,at,minimum=.5):
    """Keep automatic evidence on its anchor's side only; other half is manual."""
    if not math.isfinite(at) or not math.isfinite(minimum) or minimum<=0:raise ValueError("Некорректная позиция разреза")
    at=round(at,2)
    if at-clip.start<minimum-1e-8 or clip.end-at<minimum-1e-8:raise ValueError("Оставьте не менее 0,5 сек. с каждой стороны")
    anchor=clip.anchor
    keep_left=anchor is None or not clip.start<=anchor<=clip.end or anchor<at
    result=[]
    for keep,a,b in [(keep_left,clip.start,at),(not keep_left,at,clip.end)]:
        c=deepcopy(clip);c.start=a;c.end=b;c.bounds_edited=True;c.manual=True
        c.segments=slice_segments(c.segments,a,b)
        c.transcript=" ".join(x["text"] for x in c.segments)
        if keep:
            c.anchor=anchor if anchor is not None and a<=anchor<=b else None
            c.reasons.append("Разделён вручную; балл исходного анализа")
        else:
            c.anchor=None;c.score=0;c.signals=[];c.score_details={};c.rating=0;c.favorite=False
            c.category="Ручная метка";c.reasons=["Разделено вручную; отдельный анализ не выполнен"]
            # Don't label the continuation with an automatically generated title.
            if not c.title_edited:c.title=""
        result.append(c)
    return result
