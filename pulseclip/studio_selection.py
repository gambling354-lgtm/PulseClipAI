"""Strict event coverage plus optional, explicitly labeled corroborated candidates."""
def extras(exact,guesses,limit=8):
    """Do not let activity replace an exact/personal event. Reject mere loudness
    and overlapping candidates. Return chronological results for review."""
    chosen=list(exact)
    for c in sorted(guesses,key=lambda x:(-x.score,x.start,x.end)):
        if len(chosen)-len(exact)>=limit:break
        d=c.score_details
        g,m,v=(list(c.signals)+[0,0,0])[:3]
        combat=d.get("combat_points",0)>=5 and d.get("combat_focus_coverage",0)>=.65
        text=d.get("ocr_points",0)>=18 and (g>=.15 or v>=.2)
        reaction=d.get("speech_points",0)>=12 and (v>=.18 or g>=.18 or m>=.30)
        mixed=g>=.32 and v>=.32
        if d.get("base_score",c.score)<40 or not (combat or text or reaction or mixed):continue
        if any(min(c.end,p.end)-max(c.start,p.start)>min(4,(c.end-c.start)*.12) for p in chosen):continue
        chosen.append(c)
    return sorted(chosen,key=lambda c:(c.start,c.end))
