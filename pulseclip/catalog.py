"""Persistent local export library. File status is a stat check, not a decode/hash."""
from __future__ import annotations
import sqlite3,time,json
from pathlib import Path
from . import core,storage

FIELDS=('path','source','kind','created','size','mtime','encoder','duration','width','height','fps','start','end','score','sources')
def table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS export_catalog(
      path TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL, created REAL NOT NULL,
      size INTEGER NOT NULL, mtime INTEGER NOT NULL, encoder TEXT NOT NULL,
      duration REAL NOT NULL, width INTEGER NOT NULL,height INTEGER NOT NULL,fps REAL NOT NULL,
      start REAL,end REAL,score INTEGER)""")
    if "sources" not in {r[1] for r in con.execute("PRAGMA table_info(export_catalog)")}:
        con.execute("ALTER TABLE export_catalog ADD COLUMN sources TEXT NOT NULL DEFAULT '[]'")

def record(path,source,kind,encoder='',clip=None,stop=None):
    if kind not in ('clip','queue','montage','compilation'):raise ValueError('Unknown export kind')
    sources=list(dict.fromkeys(str(Path(x).resolve()) for x in source)) if isinstance(source,(list,tuple)) else [str(Path(source).resolve())]
    if not sources:raise ValueError("No sources")
    source_label=sources[0] if kind!="compilation" else f"Несколько записей ({len(sources)})"
    path=Path(path).resolve()
    if path.suffix.lower()!='.mp4' or not path.is_file():raise ValueError('Expected published MP4')
    st=path.stat();m=core.probe(path,stop);after=path.stat()
    if (st.st_size,st.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('Export changed during catalog registration')
    with storage.db() as con:
        table(con)
        con.execute("""INSERT INTO export_catalog(path,source,kind,created,size,mtime,encoder,duration,width,height,fps,start,end,score,sources) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(path) DO UPDATE SET source=excluded.source,kind=excluded.kind,
        created=CASE WHEN size=excluded.size AND mtime=excluded.mtime THEN created ELSE excluded.created END,
        size=excluded.size,mtime=excluded.mtime,encoder=excluded.encoder,duration=excluded.duration,
        width=excluded.width,height=excluded.height,fps=excluded.fps,start=excluded.start,end=excluded.end,score=excluded.score,sources=excluded.sources""",
        (str(path),source_label,kind,time.time(),st.st_size,st.st_mtime_ns,encoder,
         m.duration,m.width,m.height,m.fps,clip.start if clip else None,clip.end if clip else None,clip.score if clip else None,json.dumps(sources,ensure_ascii=False)))

def register(path,source,kind,encoder='',clip=None,log=lambda s:None):
    """A catalog failure must not invalidate an already published MP4."""
    try:record(path,source,kind,encoder,clip)
    except (OSError,ValueError,sqlite3.Error,core.MediaError) as e:
        log('Каталог: MP4 сохранён, но запись в каталоге не добавлена: '+str(e))
        return False
    return True

def state(row):
    try:
        p=Path(row['path']);s=p.stat()
        if not p.is_file():return 'missing'
    except FileNotFoundError:return 'missing'
    except OSError:return 'unavailable'
    return 'present' if (s.st_size,s.st_mtime_ns)==(row['size'],row['mtime']) else 'changed'

def rows(query='',status='all'):
    if status not in ('all','present','missing','changed','unavailable'):raise ValueError('Unknown filter')
    with storage.db() as con:
        table(con)
        records=con.execute('SELECT '+','.join(FIELDS)+' FROM export_catalog ORDER BY created DESC,path').fetchall()
    result=[];q=query.casefold().strip()
    for rec in records:
        row=dict(zip(FIELDS,rec))
        try:row["sources"]=json.loads(row["sources"])
        except (ValueError,TypeError):row["sources"]=[]
        if not isinstance(row["sources"],list) or not all(isinstance(s,str) for s in row["sources"]):row["sources"]=[]
        if not row["sources"]:row["sources"]=[row["source"]]
        if q and q not in (Path(row["path"]).name+" "+Path(row["source"]).name+" "+" ".join(Path(x).name for x in row["sources"])).casefold():continue
        row['status']=state(row)
        if status=='all' or row['status']==status:result.append(row)
    return result
