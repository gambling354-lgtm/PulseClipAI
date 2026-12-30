"""Offline import of a documented JSON event format and selected match-log fields.
No API calls, no automatic match matching: the user supplies source time offset.
"""
import json, math
from pathlib import Path
MAX_BYTES=80*1024*1024
def number(x):
    try:v=float(x)
    except (ValueError,TypeError):return None
    return v if math.isfinite(v) else None
def extract(data,duration,offset=0,player=0):
    offset=number(offset)
    if offset is None or not isinstance(data,dict):raise ValueError("Некорректный JSON или смещение")
    if not isinstance(player,int) or player not in range(-1,10):raise ValueError("Игрок: -1 (все) или 0–9")
    events=[]
    def add(t,label,weight=.7):
        t=number(t)
        if t is None:return
        source=t+offset
        if not 0<=source<duration:return
        label=" ".join(str(label).split())[:160]
        events.append({"time":source,"label":label or "Событие матча","source":"replay","weight":weight})
    for e in data.get("events",[]) or []:
        if isinstance(e,dict):add(e.get("time"),e.get("label") or e.get("type") or "Событие",.8)
    players=data.get("players",[]) or []
    if isinstance(players,list):
        selected=players if player==-1 else players[player:player+1]
        for p in selected:
            if not isinstance(p,dict):continue
            for e in p.get("kills_log",[]) or []:
                if isinstance(e,dict):add(e.get("time"),"Убийство: "+str(e.get("key","герой")),1.)
    for fight in data.get("teamfights",[]) or []:
        if not isinstance(fight,dict):continue
        start,end=number(fight.get("start")),number(fight.get("end"))
        if start is not None:add((start+end)/2 if end is not None and end>=start else start,"Командная драка",1.)
    for e in data.get("objectives",[]) or []:
        if not isinstance(e,dict):continue
        kind=str(e.get("type","")).upper()
        if "ROSHAN" in kind:add(e.get("time"),"Рошан",.85)
        elif "AEGIS" in kind:add(e.get("time"),"Эгида",.8)
        elif "TOWER" in kind:add(e.get("time"),"Башня",.55)
        elif "BARRACKS" in kind:add(e.get("time"),"Бараки",.65)
    seen=set();result=[]
    for e in sorted(events,key=lambda x:(x["time"],-x["weight"])):
        key=(round(e["time"],2),e["label"])
        if key not in seen:seen.add(key);result.append(e)
    if len(result)>1000:raise ValueError("Слишком много событий после фильтрации")
    return result
def load(path,duration,offset=0,player=0):
    p=Path(path)
    if p.stat().st_size>MAX_BYTES:raise ValueError("JSON больше 80 МБ")
    return extract(json.loads(p.read_text(encoding="utf-8-sig")),duration,offset,player)
