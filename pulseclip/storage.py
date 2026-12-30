import json, os, sqlite3, time
from contextlib import contextmanager
from pathlib import Path
from dataclasses import asdict
from .core import VIDEO_EXT, Clip, probe

ROOT=Path(os.environ.get("LOCALAPPDATA",Path.home()/".local"/"share"))/"PulseClipAI"
DEFAULTS={"watch":"","output":str(Path.home()/"Videos"/"PulseClip"),"count":30,"length":60,"ocr":False,"speech":False,"device":"cuda","model":"small","nvenc":True,"layout":"fit","auto":False,"auto_export":False,"deep_ocr":False,"profile":"dota","adaptive":True,"subtitles":True,"mix":True,"game_gain":"0.75","mic_gain":"1.0","fps":"60","cache":True,"learn":False,"caption_style":"pulse","caption_words":True,"srt":False,"quality":"balanced","gpu_decode":False,"replay_offset":"0","replay_player":"0","fade":False,"min_score":"0","report":True,"sound_folder":"","sound_threshold":"0.91","exclude_rejected":True,"resolution":"1080","speech_language":"auto","max_clip":"0","montage_budget":"0","save_transcript":False,"ocr_region":"full","ocr_step":"8","title_duration":"3","caption_position":"bottom","audio_profile":"off","ranker":"smart","queue_paused":False,"detect_episodes":True,"fast_audio":True,"guard_crosstalk":True,"verify_decode":False,"smart_context":True,"auto_title":False,"brand":"","use_chapters":False,"loudness_target":"off","qc_loudness":False,"protect_review":True,"guard_motion":True,"killfeed_scan":True}
def settings():
    try:loaded=json.loads((ROOT/"settings.json").read_text(encoding="utf-8"))
    except (OSError,ValueError):return DEFAULTS.copy()
    if not isinstance(loaded,dict):return DEFAULTS.copy()
    result=DEFAULTS.copy()
    for k,default in DEFAULTS.items():
        v=loaded.get(k,default)
        if type(v) is type(default):result[k]=v
    enums={"layout":{"fit","crop","follow","dual","smart_dual"},"profile":{"balanced","action","reaction","dota"},"device":{"cuda","cpu"},"model":{"tiny","base","small","medium"},"caption_style":{"classic","pulse","minimal"},"quality":{"fast","balanced","high"},"fps":{"30","60"},"replay_player":{str(i) for i in range(-1,10)},"min_score":{"0","10","15","20","25","30","40","50","60"},"sound_threshold":{"0.88","0.91","0.94"},"resolution":{"720","1080"},"speech_language":{"auto","ru","en"},"max_clip":{"0","15","30","45","60","90"},"montage_budget":{"0","30","60","90","120","180"},"ocr_region":{"full","banner"},"ocr_step":{"2","4","8"},"title_duration":{"2","3","4","5"},"caption_position":{"bottom","middle","top"},"audio_profile":{"off","speech","duck"},"ranker":{"smart","legacy"},"loudness_target":{"off","-18","-16","-14"}}
    for k,values in enums.items():
        if result[k] not in values:result[k]=DEFAULTS[k]
    # One-time upgrade from the previous factory defaults. Preserve values
    # that differ from the old defaults (likely deliberate user choices).
    schema=int(loaded.get("_schema",1) or 1)
    if schema < 2:
        if loaded.get("length",30)==30:result["length"]=45
        if loaded.get("count",8)==8:result["count"]=20
        if str(loaded.get("min_score","15"))=="15":result["min_score"]="10"
    if schema < 3:
        # Upgrade only untouched factory defaults. Account for both the v0.22
        # and v0.23 settings schemas; retain values that differ from defaults.
        if loaded.get("profile","balanced")=="balanced":result["profile"]="dota"
        old_length=30 if schema<2 else 45
        old_count=8 if schema<2 else 20
        old_min_score="15" if schema<2 else "10"
        if loaded.get("length",old_length)==old_length:result["length"]=60
        if loaded.get("count",old_count)==old_count:result["count"]=30
        if str(loaded.get("min_score",old_min_score))==old_min_score:result["min_score"]="0"
    if not 1<=result["count"]<=100:result["count"]=DEFAULTS["count"]
    if not 1<=result["length"]<=600:result["length"]=DEFAULTS["length"]
    import math
    for k in ("game_gain","mic_gain","replay_offset"):
        try:
            v=float(result[k].replace(",","."))
            if not math.isfinite(v) or (k!="replay_offset" and not 0<=v<=2):raise ValueError()
        except ValueError:result[k]=DEFAULTS[k]
    return result
def save_settings(data):
    ROOT.mkdir(parents=True,exist_ok=True)
    payload=dict(data);payload["_schema"]=3
    p=ROOT/"settings.tmp"; p.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8"); p.replace(ROOT/"settings.json")
@contextmanager
def db():
    ROOT.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(ROOT/"history.sqlite3")
    con.execute("CREATE TABLE IF NOT EXISTS jobs(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, clips TEXT, updated REAL)")
    try:
        with con: yield con
    finally: con.close()
def history():
    with db() as con: return con.execute("SELECT path,size,mtime,clips,updated FROM jobs ORDER BY updated DESC").fetchall()
def remember(path,clips,expected=None):
    s=Path(path).stat();sig=(s.st_size,s.st_mtime_ns)
    if expected is not None and sig!=tuple(expected):raise ValueError("Исходник изменился; история не перезаписана")
    payload=json.dumps([asdict(c) for c in clips],ensure_ascii=False,allow_nan=False)
    with db() as con:
        s=Path(path).stat()
        if (s.st_size,s.st_mtime_ns)!=sig:raise ValueError("Исходник изменился; история не перезаписана")
        con.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?)",(path,*sig,payload,time.time()))

def stored(path):
    try:
        s=Path(path).stat()
        with db() as con: row=con.execute("SELECT clips FROM jobs WHERE path=? AND size=? AND mtime=?",(path,s.st_size,s.st_mtime_ns)).fetchone()
        return [Clip(**x) for x in json.loads(row[0])] if row else None
    except OSError: return None
def unlocked(path):
    if os.name!="nt": return True
    import ctypes
    from ctypes import wintypes
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    k.CreateFileW.restype=wintypes.HANDLE
    k.CloseHandle.argtypes=[wintypes.HANDLE]
    h=k.CreateFileW(str(path),0x80000000,0,None,3,0x80,None)
    if h==ctypes.c_void_p(-1).value: return False
    k.CloseHandle(h); return True
class Watcher:
    def __init__(self,settle=45):
        self.settle=settle; self.seen={}; self.emitted=set()
    def scan(self,folder,now=None):
        now=time.monotonic() if now is None else now
        ready=[]; found=set()
        for p in sorted(Path(folder).glob("*")):
            if p.suffix.lower() not in VIDEO_EXT or p.name.startswith(".") or ".tmp." in p.name: continue
            try:
                if not p.is_file(): continue
                s=p.stat()
            except OSError: continue
            path=str(p.resolve()); found.add(path); sig=(s.st_size,s.st_mtime_ns)
            old=self.seen.get(path)
            if not old or old[0]!=sig: self.seen[path]=(sig,now); continue
            key=(path,*sig)
            if key not in self.emitted and s.st_size>0 and now-old[1]>=self.settle and unlocked(p):
                ready.append(path)
        self.seen={k:v for k,v in self.seen.items() if k in found}
        return ready
    def observe(self,path,now=None):
        now=time.monotonic() if now is None else now
        try:s=Path(path).stat()
        except OSError:return False
        sig=(s.st_size,s.st_mtime_ns);old=self.seen.get(path)
        if not old or old[0]!=sig:self.seen[path]=(sig,now);return False
        return s.st_size>0 and now-old[1]>=self.settle and unlocked(Path(path))
    def is_ready(self,path,now=None):
        now=time.monotonic() if now is None else now
        try: s=Path(path).stat()
        except OSError: return False
        sig=(s.st_size,s.st_mtime_ns); old=self.seen.get(path)
        return bool(old and old[0]==sig and s.st_size>0 and now-old[1]>=self.settle and unlocked(Path(path)))
    def mark(self,path):
        s=Path(path).stat(); self.emitted.add((path,s.st_size,s.st_mtime_ns))

# Persistent OBS job queue, separate from edited-clip history.
def queue_db(con):
    con.execute("CREATE TABLE IF NOT EXISTS queue_jobs(path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', updated REAL NOT NULL)")
    columns={r[1] for r in con.execute("PRAGMA table_info(queue_jobs)")}
    if "manual" not in columns:con.execute("ALTER TABLE queue_jobs ADD COLUMN manual INTEGER NOT NULL DEFAULT 0")
    con.execute("CREATE TABLE IF NOT EXISTS queue_plans(path TEXT PRIMARY KEY,size INTEGER NOT NULL,mtime INTEGER NOT NULL,plan_id TEXT NOT NULL,body TEXT NOT NULL,updated REAL NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS queue_outputs(path TEXT NOT NULL,plan_id TEXT NOT NULL,ordinal INTEGER NOT NULL,target TEXT NOT NULL,size INTEGER NOT NULL,sha256 TEXT NOT NULL,encoder TEXT NOT NULL,PRIMARY KEY(path,plan_id,ordinal))")
def enqueue(path,manual=False):
    path=str(Path(path).resolve()); s=Path(path).stat()
    with db() as con:
        queue_db(con)
        row=con.execute("SELECT size,mtime,state,manual FROM queue_jobs WHERE path=?",(path,)).fetchone()
        if row and row[2]=="running":return False
        if row and row[:2]==(s.st_size,s.st_mtime_ns):
            if not manual or row[2]=="running":return False
            if row[2]=="pending" and row[3]:return False
            con.execute("UPDATE queue_jobs SET state='pending',manual=1,error='',updated=? WHERE path=?",(time.time(),path))
            clear_plan(con,path)
            return True
        clear_plan(con,path)
        con.execute("INSERT OR REPLACE INTO queue_jobs(path,size,mtime,state,attempts,error,updated,manual) VALUES(?,?,?,'pending',0,'',?,?)",(path,s.st_size,s.st_mtime_ns,time.time(),int(manual)))
    return True
def queue_rows():
    with db() as con:
        queue_db(con);return con.execute("SELECT path,size,mtime,state,attempts,error,updated FROM queue_jobs ORDER BY updated ASC").fetchall()
def manual_paths():
    with db() as con:
        queue_db(con);return {r[0] for r in con.execute("SELECT path FROM queue_jobs WHERE manual=1")}
def manual_pending():
    with db() as con:
        queue_db(con);return {r[0] for r in con.execute("SELECT path FROM queue_jobs WHERE state='pending' AND manual=1")}
def claim(path):
    try:s=Path(path).stat()
    except OSError:return False
    with db() as con:
        queue_db(con)
        cur=con.execute("UPDATE queue_jobs SET state='running',attempts=attempts+1,error='',updated=? WHERE path=? AND size=? AND mtime=? AND state='pending'",(time.time(),path,s.st_size,s.st_mtime_ns))
        return cur.rowcount==1
def finish_job(path,state,error=""):
    if state not in {"done","failed","cancelled","pending"}:raise ValueError("Invalid job state")
    with db() as con:
        queue_db(con);con.execute("UPDATE queue_jobs SET state=?,error=?,updated=? WHERE path=? AND state='running'",(state,str(error)[:2000],time.time(),path))
def retry_job(path):
    with db() as con:
        queue_db(con)
        return con.execute("UPDATE queue_jobs SET state='pending',error='',updated=? WHERE path=? AND state IN ('failed','cancelled')",(time.time(),path)).rowcount==1
def recover_jobs():
    with db() as con:
        queue_db(con)
        con.execute("UPDATE queue_jobs SET state='pending',error='Прервано предыдущим запуском',updated=? WHERE state='running'",(time.time(),))
def clear_plan(con,path):
    con.execute("DELETE FROM queue_outputs WHERE path=?",(path,))
    con.execute("DELETE FROM queue_plans WHERE path=?",(path,))
def store_plan(path,plan):
    st=Path(path).stat()
    with db() as con:
        queue_db(con)
        row=con.execute("SELECT size,mtime,state FROM queue_jobs WHERE path=?",(path,)).fetchone()
        if row!=(st.st_size,st.st_mtime_ns,"running") or plan.get("source")!=path or plan.get("signature")!=[st.st_size,st.st_mtime_ns]:raise ValueError("План не соответствует активной записи")
        if con.execute("SELECT 1 FROM queue_plans WHERE path=?",(path,)).fetchone():raise ValueError("План уже сохранён; используйте восстановление")
        con.execute("INSERT INTO queue_plans VALUES(?,?,?,?,?,?)",(path,st.st_size,st.st_mtime_ns,plan["id"],json.dumps(plan,ensure_ascii=False,allow_nan=False),time.time()))
def get_plan(path):
    st=Path(path).stat()
    with db() as con:
        queue_db(con)
        row=con.execute("SELECT plan_id,body FROM queue_plans WHERE path=? AND size=? AND mtime=?",(path,st.st_size,st.st_mtime_ns)).fetchone()
        if not row:return None
        plan=json.loads(row[1])
        if not isinstance(plan,dict) or plan.get("id")!=row[0] or plan.get("schema")!=1:raise ValueError("Повреждён сохранённый план экспорта")
        return plan
def receipt(path,plan_id,i):
    with db() as con:
        queue_db(con)
        row=con.execute("SELECT target,size,sha256,encoder FROM queue_outputs WHERE path=? AND plan_id=? AND ordinal=?",(path,plan_id,i)).fetchone()
        return dict(zip(("target","size","sha256","encoder"),row)) if row else None
def record_output(path,plan_id,i,target,size,sha256,encoder):
    with db() as con:
        queue_db(con)
        if not con.execute("SELECT 1 FROM queue_plans WHERE path=? AND plan_id=?",(path,plan_id)).fetchone():raise ValueError("План экспорта больше не активен")
        con.execute("INSERT OR REPLACE INTO queue_outputs VALUES(?,?,?,?,?,?,?)",(path,plan_id,i,str(target),size,sha256,encoder))
def queue_progress():
    with db() as con:
        queue_db(con);rows=con.execute("SELECT p.path,p.body,COUNT(o.ordinal) FROM queue_plans p LEFT JOIN queue_outputs o ON p.path=o.path AND p.plan_id=o.plan_id GROUP BY p.path,p.body").fetchall()
    result={}
    for path,body,n in rows:
        try:result[path]=(n,len(json.loads(body)["clips"]))
        except (ValueError,TypeError,KeyError):continue
    return result
def feedback():
    """Only explicit labels from stored clips with measured source signals."""
    result=[]
    for _,_,_,data,_ in history():
        try:
            for c in json.loads(data):
                if c.get("rating") in (-1,1) and len(c.get("signals",[]))==3:
                    result.append((c["rating"],c["signals"]))
        except (ValueError,TypeError):continue
    return result
def preserve_edits(new,old):
    """Match one-to-one; retain explicit work and decisions across re-analysis."""
    output=list(new);used=set()
    for c in old:
        if "Добавлено вручную" in c.reasons:c.manual=True;c.bounds_edited=True
    for c in output:
        best=None; best_overlap=0;best_index=None
        for i,p in enumerate(old):
            if i in used:continue
            overlap=max(0,min(c.end,p.end)-max(c.start,p.start))/max(.01,min(c.end-c.start,p.end-p.start))
            if overlap>best_overlap:best=p;best_overlap=overlap;best_index=i
        if best and best_overlap>=.65:
            used.add(best_index)
            c.favorite=best.favorite;c.rating=best.rating;c.manual=best.manual
            if best.title_edited:c.title=best.title;c.title_edited=True
            if best.framing_edited:c.framing=best.framing;c.framing_edited=True
            if best.bounds_edited or best.manual:
                c.start=best.start;c.end=best.end;c.bounds_edited=True
                if best.anchor is not None:c.anchor=best.anchor
            if best.captions_edited or ((best.bounds_edited or best.manual) and best.segments):
                c.captions_edited=best.captions_edited
                c.segments=[x for x in best.segments if x["end"]>c.start and x["start"]<c.end]
                c.transcript=" ".join(x["text"] for x in c.segments)
    for i,c in enumerate(old):
        if i not in used and (c.manual or c.bounds_edited or c.captions_edited or c.title_edited or c.framing_edited or c.favorite or c.rating!=0):
            output.append(c)
    return output
def eligible(clips,only_favorites=False,exclude_rejected=True):
    return [c for c in clips if (c.favorite or not only_favorites) and (not exclude_rejected or c.rating!=-1)]
def remember_trace(path,trace):
    st=Path(path).stat()
    with db() as con:
        con.execute("CREATE TABLE IF NOT EXISTS traces(path TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,data TEXT)")
        con.execute("INSERT OR REPLACE INTO traces VALUES(?,?,?,?)",(path,st.st_size,st.st_mtime_ns,json.dumps(trace,separators=(",",":"),allow_nan=False)))
def stored_trace(path):
    try:
        st=Path(path).stat()
        with db() as con:
            con.execute("CREATE TABLE IF NOT EXISTS traces(path TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,data TEXT)")
            row=con.execute("SELECT data FROM traces WHERE path=? AND size=? AND mtime=?",(path,st.st_size,st.st_mtime_ns)).fetchone()
        return json.loads(row[0]) if row else {}
    except (OSError,ValueError):return {}
@contextmanager
def instance_lock():
    """OS-held lock is released on process exit, avoiding two active queue runners."""
    ROOT.mkdir(parents=True,exist_ok=True)
    file=(ROOT/"studio.lock").open("a+b")
    try:
        if os.name=="nt":
            import msvcrt
            file.seek(0,2)
            if file.tell()==0:file.write(b"0");file.flush()
            file.seek(0)
            try:msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:yield False;return
        else:
            import fcntl
            try:fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:yield False;return
        yield True
    finally:file.close()

def cancel_pending(path):
    with db() as con:
        queue_db(con)
        return con.execute("UPDATE queue_jobs SET state='cancelled',error='Снято с очереди',updated=? WHERE path=? AND state='pending'",(time.time(),path)).rowcount==1
def fail_missing(path):
    with db() as con:
        queue_db(con)
        return con.execute("UPDATE queue_jobs SET state='failed',error='Исходная запись отсутствует',updated=? WHERE path=? AND state='pending'",(time.time(),path)).rowcount==1
