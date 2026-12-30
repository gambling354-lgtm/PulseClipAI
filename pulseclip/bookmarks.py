"""Source-bound, local user/event hints; no video is modified."""
from __future__ import annotations
import json, math
from pathlib import Path
from . import storage

def signature(path):
    st=Path(path).stat()
    return st.st_size,st.st_mtime_ns

def normalize(items,duration):
    if not math.isfinite(duration) or duration<=0:raise ValueError("Некорректная длительность")
    result={}
    for m in items:
        at=float(m["time"]);weight=float(m.get("weight",1))
        if not math.isfinite(at) or not 0<=at<duration or not math.isfinite(weight) or not 0<=weight<=1:
            raise ValueError("Некорректная метка или время вне записи")
        at=round(at,4)
        if at>=duration:at=float(m["time"])
        label=" ".join(str(m.get("label","")).split())[:160] or "Ручная метка"
        source=str(m.get("source","manual"))
        if source not in ("manual","replay","chapter"):raise ValueError("Неизвестный источник метки")
        key=(at,label,source)
        if key not in result or weight>result[key]["weight"]:
            result[key]={"time":at,"label":label,"source":source,"weight":weight}
    if len(result)>1000:raise ValueError("Допустимо не более 1000 меток")
    return sorted(result.values(),key=lambda m:(m["time"],m["label"],m["source"]))

def table(con):
    con.execute("CREATE TABLE IF NOT EXISTS source_bookmarks(path TEXT PRIMARY KEY,size INTEGER NOT NULL,mtime INTEGER NOT NULL,body TEXT NOT NULL)")

def get(path,duration):
    p=str(Path(path).resolve());sig=signature(p)
    with storage.db() as con:
        table(con)
        row=con.execute("SELECT body FROM source_bookmarks WHERE path=? AND size=? AND mtime=?",(p,*sig)).fetchone()
    return normalize(json.loads(row[0]),duration) if row else []

def save(path,duration,items,expected):
    p=str(Path(path).resolve());sig=signature(p)
    if sig!=expected:raise ValueError("Запись изменилась. Откройте её заново.")
    clean=normalize(items,duration)
    with storage.db() as con:
        table(con)
        if signature(p)!=sig:raise ValueError("Запись изменилась во время сохранения меток")
        con.execute("INSERT OR REPLACE INTO source_bookmarks VALUES(?,?,?,?)",(p,*sig,json.dumps(clean,ensure_ascii=False,allow_nan=False)))
    return clean
