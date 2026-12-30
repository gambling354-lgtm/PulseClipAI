"""Conservative title-aware OBS track suggestions. User can always override."""
import re
PATTERNS={
    "mix":r"\b(?:mix|mixed|master|all|общая|общий|микс|все|сумма)\b",
    "game":r"\b(?:game|desktop|system|playback|игра|игровой|игровая|система|звук игры|рабочий стол)\b",
    "mic":r"\b(?:mic|microphone|voice|commentary|микрофон|голос|комментарий)\b",
}
def role(title):
    t=re.sub(r"[_/\-]+"," ",str(title).casefold())
    hits=[k for k,p in PATTERNS.items() if re.search(p,t)]
    if "mix" in hits or "game" in hits and "mic" in hits:return "mix"
    return hits[0] if len(hits)==1 else None
def suggest(tracks):
    n=len(tracks)
    if not n:return {"game":None,"mic":None,"audio":None,"mix":None,"inferred":False}
    labels=[role(t.get("title","")) for t in tracks]
    found={k:next((i for i,v in enumerate(labels) if v==k),None) for k in PATTERNS}
    # Standard OBS conventions: 3 tracks = combined/game/mic, 2 = game/mic.
    fallback={"mix":0 if n>=3 else None,"game":1 if n>=3 else 0,"mic":2 if n>=3 else 1 if n==2 else None}
    used={v for v in found.values() if v is not None}
    inferred=False
    for k in ("game","mic","mix"):
        if found[k] is not None:continue
        preferred=fallback[k]
        if preferred is None:continue
        available=[i for i,v in enumerate(labels) if v is None and i not in used]
        if preferred in available:i=preferred
        elif available:i=available[0]
        else:continue
        found[k]=i;used.add(i);inferred=True
    audio=next((found[k] for k in ("mix","game","mic") if found[k] is not None),0)
    return {**found,"audio":audio,"inferred":inferred}
