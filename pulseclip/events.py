"""Conservative OCR text evidence, independent of the game or image capture.
Labels describe possible events, not verified kills or ownership.
"""
from __future__ import annotations
import re,unicodedata
# (pattern, label, ranking bonus, family). Require complete words/phrases.
RULES=(
    (r"\bramp[аa4]ge\b|\bбуйство\b","OCR: возможный Rampage",.46,"multikill"),
    (r"\bultra\s*k[i1l]ll?\b|\bультра\s*килл?\b","OCR: возможный Ultra Kill",.40,"multikill"),
    (r"\btr[i1]ple\s*k[i1l]ll?\b|\bтройное\s+убийство\b","OCR: возможный Triple Kill",.34,"multikill"),
    (r"\bdouble\s*k[i1l]ll?\b|\bдвойное\s+убийство\b","OCR: возможный Double Kill",.24,"multikill"),
    (r"\bfirst\s*blood\b|\bпервая\s+кровь\b","OCR: возможная первая кровь",.31,"first"),
    (r"\bbeyond\s+godlike\b|\bholy\s+shit\b|\bза\s+гранью\s+божественного\b","OCR: возможная высокая серия убийств",.38,"streak"),
    (r"\bgodlike\b|\bбожество\b|\bбожественно\b","OCR: возможная серия убийств",.32,"streak"),
    (r"\bmonster\s*kill\b|\bwicked\s*sick\b|\bunstoppable\b|\bмега\s*убийство\b","OCR: возможная длинная серия убийств",.27,"streak"),
    (r"\bkilling\s*spree\b|\bdominating\b|\bmega\s*kill\b|\bсвирепствует\b","OCR: возможное продолжение серии",.20,"streak"),
    (r"\b(?:killed|slain)\b|\bубил[аи]?\b|\bубийств[оа]\b","OCR: возможное убийство в ленте",.18,"kill"),
    (r"\broshan\s+(?:has\s+been\s+)?(?:killed|slain)\b|\bрошан\s+(?:убит|повержен)\b","OCR: возможное убийство Рошана",.28,"objective"),
    (r"\btower\s+(?:has\s+been\s+)?destroyed\b|\bбашня\s+разрушена\b","OCR: возможное разрушение башни",.19,"objective"),
)
COMPILED=[(re.compile(p,re.I),label,weight,family) for p,label,weight,family in RULES]
WEIGHTS={label:weight for _,label,weight,_ in RULES}
FAMILIES={label:family for _,label,_,family in RULES}
def classify(text):
    text=unicodedata.normalize("NFKC",text).casefold()
    text=re.sub(r"[-_\s]+"," ",text)
    found={}
    for rx,label,weight,family in COMPILED:
        if rx.search(text) and (family not in found or weight>found[family][1]):found[family]=(label,weight)
    return [label for label,_ in sorted(found.values(),key=lambda x:-x[1])]
def strength(labels):
    return max((WEIGHTS.get(label,.20) for label in labels),default=0)
def sweep_points(duration,interval=8,limit=360):
    """Bounded independently sampled timestamps; distributed all the way to the end."""
    import math
    n=max(1,math.ceil(duration));step=max(interval,math.ceil(n/limit))
    return list(range(0,n,step))
def consolidate(observations,gap=5):
    """Collapse repeat readings of persistent overlays; keep first observed time.
    Separate equal events beyond the gap; no claim to know the actual event onset.
    """
    grouped={}
    for sample in sorted(observations,key=lambda x:x["time"]):
        for label in sample["labels"]:
            rows=grouped.setdefault(label,[]);at=float(sample["time"])
            if rows and at-rows[-1]["last"]<=gap:
                rows[-1]["last"]=at;rows[-1]["count"]+=1
            else:rows.append({"time":at,"last":at,"label":label,"count":1})
    return sorted([row for rows in grouped.values() for row in rows],key=lambda x:(x["time"],-WEIGHTS.get(x["label"],.2)))
def anchor_for(candidate,labels,observations,radius):
    hits=[x for x in observations if x["label"] in labels and min(abs(x["time"]-candidate),abs(x["last"]-candidate))<=radius]
    if not hits:return float(candidate)
    hit=max(hits,key=lambda x:(WEIGHTS.get(x["label"],.2),-abs(x["time"]-candidate)))
    return hit["time"]

def temporal_evidence(samples,gap=5,persistent_seconds=12):
    """Deduplicate observations including negative OCR samples.
    A continuously visible label is not proof of a new game event.
    Return accepted and persistent spans separately; no semantic kill claims.
    """
    distinct={}
    for sample in samples:
        at=float(sample["time"])
        distinct.setdefault(at,set()).update(x for x in sample["labels"] if x in WEIGHTS)
    ordered=sorted(distinct.items());groups={}
    for index,(at,labels) in enumerate(ordered):
        for label in sorted(labels):
            spans=groups.setdefault(label,[])
            if spans and at-spans[-1]["last"]<=gap and index-spans[-1]["index"]<=2:
                spans[-1].update(last=at,index=index,count=spans[-1]["count"]+1)
            else:spans.append({"time":at,"last":at,"label":label,"count":1,"index":index})
    accepted=[];ignored=[]
    for spans in groups.values():
        for row in spans:
            row.pop("index")
            if row["count"]>=3 and row["last"]-row["time"]>=persistent_seconds:ignored.append(row)
            else:accepted.append(row)
    key=lambda x:(x["time"],-WEIGHTS[x["label"]],x["label"])
    return sorted(accepted,key=key),sorted(ignored,key=key)
