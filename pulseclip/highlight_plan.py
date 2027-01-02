"""Plan clips around observed event spans, not padded-window overlap.
No semantic claims: combat = correlated game sound/motion, voice = acoustic/text
candidate; only K/D/A / GSI / matched log supplies counts of player kills.
"""
from __future__ import annotations

import math
from copy import deepcopy
from . import core

MAX_CONTEXT = 120.0


def _span(a,b,duration):
    try:
        a,b=float(a),float(b)
        if math.isfinite(a) and math.isfinite(b) and 0<=a<b<=duration+1e-6:
            return a,min(b,duration)
    except (TypeError,ValueError,OverflowError):
        pass
    return None


def _times(c):
    try:
        return sorted(float(t) for t in c.score_details.get("times",[]) if math.isfinite(float(t)))
    except (TypeError,ValueError,OverflowError):
        return []


def _combat_hits(rows,duration):
    out=[]
    for h in rows:
        try:
            span=_span(h["start"],h["end"],duration)
            strength=float(h["strength"]);contrast=float(h["contrast"]);active=float(h["active_seconds"])
            if not span or not all(math.isfinite(x) for x in (strength,contrast,active)):continue
            a,b=span
            # A strong steady signal alone (music, fountain, scrolling) is
            # not evidence for a distinct combat. Require contrast/density.
            if strength<.5 or contrast<.065 or active<3 or active/(b-a)<.40:continue
            out.append((a,b,strength))
        except (KeyError,ValueError,TypeError,OverflowError):continue
    return sorted(out)


def _distance(t,a,b):return max(a-t,t-b,0.)


def _expand(c,a,b,duration,cap):
    """Expand only, within source and explicit safety limit. Never lose an event."""
    a=max(0,min(c.start,a));b=min(duration,max(c.end,b))
    # Original requested context takes precedence over an optional expansion.
    cap=max(cap,c.end-c.start)
    if b-a>cap+1e-8:
        left=c.start-a;right=b-c.end
        spare=max(0,cap-(c.end-c.start))
        factor=spare/max(1e-9,left+right)
        a=c.start-left*factor;b=c.end+right*factor
    c.start=max(0,a);c.end=min(duration,b)


def _merge_kills(group):
    c=deepcopy(group[0]);d=c.score_details
    pairs=[]
    for x in group:
        row=x.score_details
        times=row.get("times",[]);counts=row.get("event_counts",[])
        if len(times)!=len(counts) or sum(counts)!=row.get("player_kills"):return None
        pairs.extend(zip(times,counts))
    pairs.sort()
    c.start=min(x.start for x in group);c.end=max(x.end for x in group)
    d.update(times=[t for t,n in pairs],event_counts=[n for t,n in pairs],
             player_kills=sum(n for t,n in pairs),uncertainty=max(x.score_details.get("uncertainty",0) for x in group))
    d["source"]=", ".join(dict.fromkeys(x.score_details.get("source","") for x in group))
    c.score=min(100,82+4*d["player_kills"]);c.anchor=pairs[0][0]
    c.reasons=[f"Убийств игрока по источнику: {d['player_kills']}",d["source"],
               "Время: "+", ".join(f"{t:.1f} с" for t,n in pairs)]
    if d["uncertainty"]:c.reasons.append(f"Время приблизительное, до {d['uncertainty']:.1f} с неопределённости")
    return c


def refine_kills(exact,episodes,duration,cap=MAX_CONTEXT):
    """Use actual fight spans even if the global candidate ranker rejected them.
    Merge groups only within one observed, bounded episode; never transitively
    join an entire recording. All counts and timestamps survive unchanged.
    """
    clips=sorted((deepcopy(c) for c in exact),key=lambda c:c.start)
    hits=_combat_hits(episodes,duration)
    for a,b,strength in sorted(hits,key=lambda h:(-h[2],h[0])):
        associated=[c for c in clips if any(_distance(t,a,b)<=2 for t in _times(c))]
        if not associated:continue
        # A long detected episode can contain several distinct kill groups.
        # Do not let its global focus overwrite their local contexts.
        if len(associated)>1 and max(b+8,max(c.end for c in associated))-min(a-6,min(c.start for c in associated))<=cap:
            merged=_merge_kills(associated)
            if merged is not None:
                clips=[c for c in clips if all(c is not x for x in associated)]+[merged]
                associated=[merged]
        for c in associated:
            times=_times(c)
            if not times:continue
            # Restrict expansion for long episodes to the local group.
            ea=max(a,times[0]-55);eb=min(b,times[-1]+55)
            # If another confirmed group belongs to the same long episode,
            # keep the extra context local, rather than duplicating its kills.
            previous=[t for x in clips if x is not c for t in _times(x) if t<times[0]]
            following=[t for x in clips if x is not c for t in _times(x) if t>times[-1]]
            if previous:ea=max(ea,(max(previous)+times[0])/2)
            if following:eb=min(eb,(min(following)+times[-1])/2)
            if eb<=ea:continue
            _expand(c,ea-6,eb+8,duration,cap)
            d=c.score_details;d["has_combat_candidate"]=True
            # Store only source evidence actually in this clip, not padded
            # boundaries or unrelated portions of a long episode.
            span=[max(c.start,ea),min(c.end,eb)]
            if span[1]>span[0]:
                d.setdefault("combat_evidence_spans",[]).append(span)
            note="Границы уточнены по совместной игровой активности (не подтверждённый тимфайт)"
            if note not in c.reasons:c.reasons.insert(1,note)
    return sorted(clips,key=lambda c:(c.start,c.end))


def _event_span(c,duration):
    d=c.score_details
    if d.get("voice_reaction"):return _span(d.get("voice_start"),d.get("voice_end"),duration)
    if d.get("participation_candidate"):
        a,b=d["participation_span"];return _span(a,max(a+.001,b),duration)
    if d.get("hp_recovery"):return _span(d.get("low_at"),d.get("recovered_at"),duration)
    if d.get("combat_points",0)>=5:
        s=_span(d.get("combat_start"),d.get("combat_end"),duration)
        if s:return s
    if c.anchor is not None:
        return _span(max(0,c.anchor-.25),min(duration,c.anchor+.25),duration)
    return None


def _overlap(a,b,c,d):return max(0,min(b,d)-max(a,c))


def _attach_voice(c,v,span,duration,cap):
    a,b=span;d=c.score_details
    # Cover the full reaction with short aftermath, plus nearby sentence setup.
    # Do not use the other candidate's entire arbitrary padded window.
    old=c.start,c.end
    setup=v.score_details.get("dialogue_setup")
    left=max(a-5,v.start)
    if setup:left=min(left,setup[0]-.5)
    _expand(c,left,min(b+5,v.end),duration,cap)
    if not (c.start<=a and c.end>=b):
        c.start,c.end=old
        return False
    d["has_voice_reaction"]=True
    entry={"start":a,"end":b,"role":v.score_details.get("voice_role","Голос"),
           "evidence":v.score_details.get("voice_evidence","acoustic")}
    if entry not in d.setdefault("voice_events",[]):d["voice_events"].append(entry)
    role=entry["role"]
    if role not in d.setdefault("voice_sources",[]):d["voice_sources"].append(role)
    msg="Голосовой кандидат: "+role+" • "+(v.reasons[1] if len(v.reasons)>1 else v.category)
    if msg not in c.reasons:c.reasons.insert(1,msg)
    return True


def _near_kill(c,a,b):
    # A reaction in the padding of an unrelated kill is not automatically
    # part of that kill. Require proximity to an actual kill or observed fight.
    t=(a+b)/2
    distance=min((_distance(t,x,x) for x in _times(c)),default=math.inf)
    spans=c.score_details.get("combat_evidence_spans",[])
    if c.score_details.get("participation_span"):spans=spans+[c.score_details["participation_span"]]
    for x,y in spans:
        distance=min(distance,_distance(t,x,y))
    return distance


def _trim_padding(c,span,chosen,duration):
    """Trim overlapping *padding* only, not the independent event itself."""
    c=deepcopy(c);a,b=span
    setup=c.score_details.get("dialogue_setup")
    if setup:a=min(a,setup[0])
    for p in chosen:
        if _overlap(a,b,p.start,p.end)>0:continue
        if p.end<=a and p.end>c.start:c.start=max(c.start,min(a-3,p.end))
        if p.start>=b and p.start<c.end:c.end=min(c.end,max(b+3,p.start))
    c.start=max(0,c.start);c.end=min(duration,c.end)
    return c


def filter_mic_copies(guesses,trace,duration):
    """Suppress only conservatively verified duplicated game audio.
    High correlation and a quiet residual must cover the measured reaction;
    correlation alone is insufficient and independent speech is retained.
    In ambiguous cases keep the candidate (recall over speculative removal).
    """
    copies=trace.get("duplicate_audio",[]);residual=trace.get("mic_residual_db",[])
    if not copies or not residual:return list(guesses),0
    kept=[];removed=0
    for v in guesses:
        d=v.score_details;s=_event_span(v,duration)
        if d.get("voice_role")!="Микрофон" or not s:
            kept.append(v);continue
        channels=set(d.get("voice_evidences",[]) or [d.get("voice_evidence","acoustic")])
        a,b=s
        lo=max(0,math.floor(a));hi=min(len(copies),len(residual),math.ceil(b))
        total=b-a;covered=0.
        for i in range(lo,hi):
            if copies[i]>=.94 and residual[i]<=-45:
                covered+=_overlap(a,b,i,i+1)
        if covered>=.85*total and channels=={"acoustic"}:
            removed+=1;continue
        kept.append(v)
    return kept,removed


def diverse_budget(pool,duration,limit):
    """Keep the strongest ~ two thirds and use the remaining slots to
    cover less represented 5-minute sections, only among comparable scores.
    This is selection diversification, not a new event detector.
    """
    ranked=sorted(pool,key=lambda c:(-c.score,c.start,c.end))
    if limit<=0:return []
    if len(ranked)<=limit or limit<4 or duration<600:return ranked[:limit]
    top=max(1,math.ceil(limit*.65));selected=ranked[:top];seen={id(c) for c in selected}
    def section(c):
        at=c.anchor if c.anchor is not None and math.isfinite(c.anchor) else (c.start+c.end)/2
        return max(0,int(at//300))
    counts={}
    for c in selected:counts[section(c)]=counts.get(section(c),0)+1
    # Avoid promoting weak candidates merely to fill a distant interval.
    threshold=max(55,ranked[0].score-18)
    eligible=[c for c in ranked[top:] if c.score>=threshold]
    while eligible and len(selected)<limit:
        c=min(eligible,key=lambda c:(counts.get(section(c),0),-c.score,c.start,c.end))
        selected.append(c);seen.add(id(c));counts[section(c)]=counts.get(section(c),0)+1
        eligible=[x for x in eligible if x is not c]
    for c in ranked:
        if len(selected)>=limit:break
        if id(c) not in seen:selected.append(c);seen.add(id(c))
    return selected


def voice(exact,guesses,duration,limit=20,cap=MAX_CONTEXT):
    """Join corroborating voice hits, retain independent reactions even if
    their video padding overlaps a kill. The reaction budget is independent.
    """
    chosen=list(exact);added=[]
    for v in sorted(guesses,key=lambda x:(-x.score,x.start,x.end)):
        span=_event_span(v,duration)
        if not span:continue
        a,b=span
        nearby=sorted((c for c in exact if (c.score_details.get("player_kills") or c.score_details.get("participation_candidate")) and _near_kill(c,a,b)<=9),
                      key=lambda c:(_near_kill(c,a,b),c.start))
        if nearby and _attach_voice(nearby[0],v,span,duration,cap):continue
        # Copies on two audio tracks are candidates for the same reaction
        # only when actual observed spans overlap or anchors nearly agree.
        duplicate=next((c for c in added if (s:=_event_span(c,duration)) and
                        (_overlap(a,b,*s)>=.55*min(b-a,s[1]-s[0]) or
                         (c.anchor is not None and v.anchor is not None and abs(c.anchor-v.anchor)<=1.2))),None)
        if duplicate:
            da,db=_event_span(duplicate,duration)
            old=duplicate.start,duplicate.end
            _expand(duplicate,a,b,duration,cap)
            if not (duplicate.start<=min(a,da) and duplicate.end>=max(b,db)):
                duplicate.start,duplicate.end=old
                added.append(deepcopy(v))
                continue
            duplicate.score_details.update(voice_start=min(a,da),voice_end=max(b,db))
            roles=duplicate.score_details.setdefault("voice_sources",[duplicate.score_details.get("voice_role","Голос")])
            role=v.score_details.get("voice_role","Голос")
            if role not in roles:roles.append(role)
            continue
        if limit<=0:continue
        # First deduplicate actual reactions, then decide which clips spend
        # the limited review budget. Unselected candidates must not trim others.
        added.append(deepcopy(v))
    selected=[]
    for c in diverse_budget(added,duration,limit):
        span=_event_span(c,duration)
        if span:selected.append(_trim_padding(c,span,chosen+selected,duration))
    return sorted(chosen+selected,key=lambda c:(c.start,c.end))


def episode_candidates(rows,duration,cap=MAX_CONTEXT):
    """Recover strong bounded raw episodes missed by the first-stage ranker.
    This pool is still heuristic; rank and deduplicate it against all sources.
    """
    from . import episodes
    out=[]
    valid=set(_combat_hits(rows,duration))
    for h in rows:
        try:
            a,b,strength=float(h["start"]),float(h["end"]),float(h["strength"])
            if (a,b,strength) not in valid:continue
            t=float(h["time"]);fa=float(h["focus_start"]);fb=float(h["focus_end"])
            if not (a<=fa<=t<=fb<=b and fa<fb):continue
            start,end=episodes.context_bounds(h,duration,before=12,after=18,max_clip=cap)
            coverage=_overlap(start,end,fa,fb)/(fb-fa)
            if coverage<.65:continue
            score=round(min(85,42+35*strength))
            out.append(core.Clip(start,end,score,
                ["Совместная игровая активность: звук и движение; не подтверждённая драка",
                 "Эпизод добавлен по полной временной шкале, независимо от пиков общего рейтинга"],
                category="Кандидат • тимфайт",anchor=t,
                score_details={"combat_points":round(14*strength*coverage,2),
                    "combat_focus_coverage":coverage,"combat_start":a,"combat_end":b,
                    "combat_contrast":h["contrast"],"combat_focus_start":fa,"combat_focus_end":fb,"raw_episode_candidate":True}))
        except (ValueError,TypeError,KeyError,OverflowError):continue
    return out


def supplements(exact,guesses,duration,limit=8):
    """Require corroboration, then compare actual events rather than padding.
    Near-duplicate automatic candidates cannot spend the whole review budget.
    """
    chosen=list(exact);added=[];spans={}
    for c in sorted(guesses,key=lambda x:(-x.score,x.start,x.end)):
        if limit<=0:break
        d=c.score_details
        g,m,v=(list(c.signals)+[0,0,0])[:3]
        combat=d.get("combat_points",0)>=5 and d.get("combat_focus_coverage",0)>=.65 and d.get("combat_contrast",0)>=.065
        text=d.get("ocr_points",0)>=18 and (g>=.15 or v>=.2)
        reaction=d.get("speech_points",0)>=12 and (v>=.18 or g>=.18 or m>=.30)
        mixed=g>=.34 and v>=.34 and d.get("persistence",0)>=.18 and d.get("local_contrast",0)>=.065
        if d.get("base_score",c.score)<40 or not (combat or text or reaction or mixed):continue
        span=_event_span(c,duration)
        if not span:continue
        a,b=span
        # A combat candidate may be very long; use the actual retained focus
        # when only a bounded part of the episode is visible.
        if combat and (a<c.start or b>c.end):
            span=_span(d.get("combat_focus_start"),d.get("combat_focus_end"),duration) or (max(a,c.start),min(b,c.end))
            a,b=span
        if b<=a:continue
        if combat and any(a<=t<=b for p in chosen for t in _times(p)):continue
        if any(p.start<=a and p.end>=b for p in chosen):continue
        if any((s:=spans[id(p)]) and
               (_overlap(a,b,*s)>=.45*min(b-a,s[1]-s[0]) or
                (p.anchor is not None and c.anchor is not None and abs(p.anchor-c.anchor)<3))
               for p in added):continue
        copy=deepcopy(c);added.append(copy);spans[id(copy)]=span
    selected=[]
    for c in diverse_budget(added,duration,limit):
        span=spans[id(c)]
        if span:selected.append(_trim_padding(c,span,chosen+selected,duration))
    return sorted(chosen+selected,key=lambda c:(c.start,c.end))
