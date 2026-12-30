"""Persistent Studio queue. One isolated worker; unfinished items can be retried."""
from pathlib import Path
import time, json
from . import core, storage, studio_prefs
from .cache import fingerprint

def table(con):
    con.execute("CREATE TABLE IF NOT EXISTS studio_batch(path TEXT PRIMARY KEY, identity TEXT, state TEXT, count INTEGER, note TEXT, updated REAL)")
def rows():
    with storage.db() as con:
        table(con)
        return [dict(zip(("path","state","count","note"),x)) for x in con.execute("SELECT path,state,count,note FROM studio_batch ORDER BY updated DESC LIMIT 300")]
def put(path,identity,state,count=0,note=""):
    with storage.db() as con:
        table(con)
        con.execute("INSERT OR REPLACE INTO studio_batch VALUES(?,?,?,?,?,?)",(path,json.dumps(identity),state,count,str(note)[:1500],time.time()))
def run(paths,prefs,stop,progress,log,execute):
    cfg=studio_prefs.validate(prefs);paths=list(dict.fromkeys(str(Path(p).resolve()) for p in paths))[:300]
    if not paths:raise ValueError("Нет записей")
    for p in paths:
        put(p,None,"queued")
    finished=[]
    for i,p in enumerate(paths):
        core.check_cancel(stop)
        ident=None
        def stage(f,s):progress((i+max(0,min(1,f)))/len(paths),f"{i+1}/{len(paths)} • {Path(p).name} • {s}")
        try:
            if not storage.unlocked(p):raise ValueError("Файл занят или отсутствует")
            ident=fingerprint(p);put(p,ident,"running");stage(0,"Проверка записи")
            data=execute({"kind":"load","path":p},stop,stage,log)
            if data["identity"]!=ident:raise ValueError("Запись изменилась")
            m=data["media"];roles=data["roles"]
            mode=cfg["mode"]
            result=execute(dict(kind="analyze",media=m,identity=ident,mode=mode,roi=None,
                profile_roi=cfg["roi_profiles"].get(f"{m['width']}x{m['height']}"),game=roles.get("game"),mic=roles.get("mic"),
                prefs=cfg,speech=cfg["speech"],device=cfg["speech_device"],gpu_decode=cfg["gpu_decode"]),stop,stage,log)
            core.check_cancel(stop)
            n=len(result["clips"])
            if not n and storage.stored(p) is None:storage.remember(p,[],ident[1:3])
            put(p,ident,"done" if n else "empty",n,result.get("note",""));finished.append((p,n))
        except core.Cancelled:
            put(p,ident,"cancelled",note="Можно повторить");raise
        except Exception as e:
            put(p,ident,"failed",note=str(e));log("Очередь: "+Path(p).name+": "+str(e))
        stage(1,"Завершено")
    return {"finished":len(finished),"total":len(paths),"clips":sum(n for _,n in finished),"rows":rows()}
