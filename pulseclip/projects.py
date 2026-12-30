"""Portable, private edit snapshots bound to sampled source content.

No absolute source path, executable code, full speech trace, or video in the
snapshot. A moved or renamed copy can be explicitly associated by the user.
"""
from __future__ import annotations
from dataclasses import asdict,fields
import hashlib,json,math,os,tempfile,time
from pathlib import Path
from . import core,storage,bookmarks,source_tracks,framing
from .cache import fingerprint

MAX_BYTES=32*1024*1024
MAX_CLIPS=1000
BLOCK=65536
SCHEMA=1

def identity(path,stop=None):
    """Sample five evenly distributed 64 KiB regions; NOT a full-file hash."""
    p=Path(path);before=p.stat();size=before.st_size
    if size<=0:raise ValueError("Исходник пуст")
    h=hashlib.sha256()
    with p.open("rb") as f:
        for i in range(5):
            core.check_cancel(stop)
            offset=max(0,size-BLOCK)*i//4
            f.seek(offset);h.update(f.read(BLOCK))
    after=p.stat()
    if (size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError("Исходник изменился во время проверки")
    return {"size":size,"sample_sha256":h.hexdigest()}

def number(v,lo,hi):
    return type(v) in (int,float) and lo<=v<=hi and math.isfinite(v)

def string(v,limit):
    return isinstance(v,str) and len(v)<=limit and "\x00" not in v

def json_safe(v,depth=0):
    if depth>8:return False
    if v is None or type(v) is bool:return True
    if type(v) in (int,float):return number(v,-1e12,1e12)
    if isinstance(v,str):return string(v,100000)
    if isinstance(v,list):return len(v)<=10000 and all(json_safe(x,depth+1) for x in v)
    if isinstance(v,dict):return len(v)<=1000 and all(string(k,160) and json_safe(x,depth+1) for k,x in v.items())
    return False

def decode_clip(row,duration):
    if not isinstance(row,dict) or not json_safe(row):raise ValueError("Некорректные данные клипа")
    required={"start","end","score","reasons"}
    if not required<=row.keys() or not row.keys()<={x.name for x in fields(core.Clip)}:raise ValueError("Неизвестная структура клипа")
    c=core.Clip(**row)
    if not number(c.start,0,duration+.01) or not number(c.end,0,duration+.01) or c.end<=c.start:raise ValueError("Границы клипа вне исходника")
    if type(c.score) is not int or not 0<=c.score<=100 or type(c.rating) is not int or c.rating not in (-1,0,1):raise ValueError("Некорректные оценки")
    if any(type(getattr(c,k)) is not bool for k in ("favorite","captions_edited","bounds_edited","manual","title_edited","framing_edited")):raise ValueError("Некорректные флаги клипа")
    if not isinstance(c.reasons,list) or len(c.reasons)>100 or not all(string(r,400) for r in c.reasons):raise ValueError("Некорректные признаки")
    if not all(string(v,n) for v,n in [(c.title,80),(c.transcript,100000),(c.category,160)]):raise ValueError("Некорректный текст клипа")
    if c.anchor is not None and not number(c.anchor,0,duration+.01):raise ValueError("Некорректный якорь")
    if not isinstance(c.signals,list) or len(c.signals)>3 or any(not number(v,0,1) for v in c.signals):raise ValueError("Некорректные сигналы")
    if not isinstance(c.score_details,dict) or not isinstance(c.framing,dict):raise ValueError("Некорректные параметры")
    c.framing=framing.settings(c.framing.get("layout",""),c.framing.get("position")) if c.framing else {}
    if not isinstance(c.segments,list) or len(c.segments)>10000:raise ValueError("Некорректные субтитры")
    for seg in c.segments:
        if not isinstance(seg,dict) or not number(seg.get("start"),0,duration+.01) or not number(seg.get("end"),0,duration+.01) or seg["start"]>=seg["end"] or not string(seg.get("text"),10000):
            raise ValueError("Некорректный сегмент субтитров")
        words=seg.get("words",[])
        if not isinstance(words,list) or len(words)>10000:raise ValueError("Некорректные слова")
        for w in words:
            if not isinstance(w,dict) or not number(w.get("start"),0,duration+.01) or not number(w.get("end"),0,duration+.01) or w["start"]>=w["end"] or not string(w.get("word"),1000):raise ValueError("Некорректная временная метка слова")
    # Imported labels cannot claim a new automatic interpretation.
    # Preserve the existing score and editing decisions, but not UI audit state.
    return c

def validate(data):
    if not isinstance(data,dict) or type(data.get("schema")) is not int or data["schema"]!=SCHEMA or data.get("kind")!="pulseclip-project":raise ValueError("Неподдерживаемый формат проекта")
    source=data.get("source")
    if not isinstance(source,dict):raise ValueError("Нет сведений об исходнике")
    name=source.get("name")
    if not string(name,255) or not name or name in (".","..") or "/" in name or "\\" in name or ":" in name:raise ValueError("Имя исходника должно быть без пути")
    size=source.get("size");sha=source.get("sample_sha256")
    if type(size) is not int or size<=0 or not string(sha,64) or len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):raise ValueError("Некорректная подпись исходника")
    d=source.get("duration");w=source.get("width");h=source.get("height");n=source.get("audio_count")
    if not number(d,.001,86400*7) or type(w) is not int or type(h) is not int or not 1<=w<=16384 or not 1<=h<=16384 or type(n) is not int or not 0<=n<=256:raise ValueError("Некорректные параметры исходника")
    if not number(source.get("fps"),0,1000):raise ValueError("Некорректная частота кадров")
    rows=data.get("clips")
    if not isinstance(rows,list) or len(rows)>MAX_CLIPS:raise ValueError("Допустимо не более 1000 клипов")
    clips=[decode_clip(c,d) for c in rows]
    marks=data.get("bookmarks",[])
    if not isinstance(marks,list) or len(marks)>1000 or any(not isinstance(m,dict) or not number(m.get("time"),0,d) or not number(m.get("weight",1),0,1) or not string(m.get("label",""),160) or m.get("source","manual") not in ("manual","replay","chapter") for m in marks):raise ValueError("Некорректные метки")
    roles=data.get("roles")
    return {"source":source,"clips":clips,"bookmarks":bookmarks.normalize(marks,d),"roles":source_tracks.validate(roles,n) if roles is not None else None}

def build(media,clips,marks,roles,expected=None,stop=None):
    before=tuple(fingerprint(media.path))
    if expected is not None and before!=tuple(expected):raise ValueError("Исходник изменился")
    sig=identity(media.path,stop)
    if tuple(fingerprint(media.path))!=before:raise ValueError("Исходник изменился")
    data={"schema":SCHEMA,"kind":"pulseclip-project","source":{"name":Path(media.path).name,**sig,"duration":media.duration,"width":media.width,"height":media.height,"audio_count":len(media.audio),"fps":media.fps},"clips":[asdict(c) for c in clips],"bookmarks":marks,"roles":roles}
    validate(data)
    return data

def save(path,data):
    validate(data);path=Path(path).resolve()
    if path.exists():raise ValueError("Файл проекта уже существует")
    raw=json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2).encode("utf-8")
    if len(raw)>MAX_BYTES:raise ValueError("Проект превышает 32 МиБ")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            tmp=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
        # Atomic publication on filesystems supporting hardlinks; otherwise
        # reserve a new destination exclusively, never overwrite an old project.
        try:os.link(tmp,path)
        except FileExistsError:raise ValueError("Файл проекта уже существует")
        except OSError:
            with path.open("xb") as file:
                try:file.write(raw);file.flush();os.fsync(file.fileno())
                except BaseException:
                    file.close();path.unlink(missing_ok=True);raise
        return path
    finally:
        if tmp:tmp.unlink(missing_ok=True)

def read(path):
    with Path(path).open("rb") as f:raw=f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError("Проект превышает 32 МиБ")
    try:data=json.loads(raw)
    except (ValueError,UnicodeError,RecursionError) as exc:raise ValueError("Некорректный JSON проекта") from exc
    return validate(data)

def match(project,path,stop=None):
    checked=project["source"];sig=identity(path,stop)
    if sig!={k:checked[k] for k in ("size","sample_sha256")}:raise ValueError("Содержимое выбранной записи не совпадает с проектом")
    m=core.probe(path,stop)
    if (m.width,m.height,len(m.audio))!=(checked["width"],checked["height"],checked["audio_count"]) or abs(m.duration-checked["duration"])>.05 or abs(m.fps-checked["fps"])>.05:
        raise ValueError("Параметры выбранной записи не совпадают с проектом")
    return m

def restore(project,path,stop=None):
    """Merge a snapshot without deleting existing edits, markers, or track roles."""
    before=tuple(fingerprint(path));m=match(project,path,stop)
    if tuple(fingerprint(path))!=before:raise ValueError("Исходник изменился")
    with storage.db() as con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT clips FROM jobs WHERE path=? AND size=? AND mtime=?",(m.path,before[1],before[2])).fetchone()
        current=json.loads(row[0]) if row else []
        # Exact content dedup, so two genuine edit variants are retained.
        keys={json.dumps(c,ensure_ascii=False,sort_keys=True) for c in current}
        imported=0
        for c in project["clips"]:
            core.check_cancel(stop)
            body=asdict(c);key=json.dumps(body,ensure_ascii=False,sort_keys=True)
            if key not in keys:current.append(body);keys.add(key);imported+=1
        if len(current)>MAX_CLIPS:raise ValueError("Слишком много клипов после объединения")
        bookmarks.table(con)
        row=con.execute("SELECT body FROM source_bookmarks WHERE path=? AND size=? AND mtime=?",(m.path,before[1],before[2])).fetchone()
        marks=bookmarks.normalize((json.loads(row[0]) if row else [])+project["bookmarks"],m.duration)
        source_tracks.table(con)
        saved=con.execute("SELECT roles FROM source_tracks WHERE path=? AND identity=?",(m.path,json.dumps(before))).fetchone()
        core.check_cancel(stop)
        if tuple(fingerprint(path))!=before:raise ValueError("Исходник изменился")
        con.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?)",(m.path,before[1],before[2],json.dumps(current,ensure_ascii=False,allow_nan=False),time.time()))
        con.execute("INSERT OR REPLACE INTO source_bookmarks VALUES(?,?,?,?)",(m.path,before[1],before[2],json.dumps(marks,ensure_ascii=False,allow_nan=False)))
        if not saved and project["roles"] is not None:
            con.execute("INSERT OR REPLACE INTO source_tracks VALUES(?,?,?)",(m.path,json.dumps(before),json.dumps(project["roles"])))
    return m,imported
