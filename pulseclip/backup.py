"""Portable local backup of application state, not media files or cache.
Verification does not restore or mutate the live database.
"""
from __future__ import annotations
import hashlib,json,sqlite3,tempfile,time,zipfile
from pathlib import Path
from . import core,storage
FILES=("settings.json","history.sqlite3")
MAX_BYTES=2*1024**3

def digest_stream(f,stop=None,output=None):
    h=hashlib.sha256();size=0
    while True:
        core.check_cancel(stop);block=f.read(1024*1024)
        if not block:break
        size+=len(block)
        if size>MAX_BYTES:raise ValueError("Слишком большой файл резервной копии")
        h.update(block)
        if output is not None:output.write(block)
    return {"bytes":size,"sha256":h.hexdigest()}

def create(dest,stop=None,progress=lambda p,s:None):
    dest=Path(dest).resolve()
    if dest.exists():raise ValueError("Резервная копия уже существует")
    if dest.suffix.lower()!=".zip":raise ValueError("Резервная копия должна иметь расширение .zip")
    dest.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);core.check_cancel(stop)
        # Ensure schema exists, then use SQLite's online backup API.
        with storage.db():pass
        progress(.15,"Снимок локальной истории")
        src=sqlite3.connect(storage.ROOT/"history.sqlite3",timeout=10)
        target=sqlite3.connect(root/"history.sqlite3")
        try:
            def cb(status,remaining,total):
                core.check_cancel(stop);progress(.15+.50*(1-remaining/max(1,total)),"Снимок локальной истории")
            src.backup(target,pages=128,progress=cb,sleep=.05)
            if target.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise core.MediaError("Снимок SQLite повреждён")
        finally:target.close();src.close()
        (root/"settings.json").write_text(json.dumps(storage.settings(),ensure_ascii=False,indent=2),encoding="utf-8")
        manifest={"schema":1,"created":time.strftime("%Y-%m-%dT%H:%M:%S%z"),"files":{}}
        for name in FILES:
            core.check_cancel(stop)
            p=root/name
            if p.stat().st_size>MAX_BYTES:raise core.MediaError("Слишком большой файл истории")
            with p.open("rb") as f:manifest["files"][name]=digest_stream(f,stop)
        progress(.75,"Упаковка резервной копии")
        try:
            with tempfile.NamedTemporaryFile(dir=dest.parent,suffix=".tmp",delete=False) as f:temp=Path(f.name)
            with zipfile.ZipFile(temp,"w",zipfile.ZIP_DEFLATED) as z:
                for name in FILES:
                    with (root/name).open("rb") as src,z.open(name,"w") as dst:digest_stream(src,stop,dst)
                z.writestr("manifest.json",json.dumps(manifest,ensure_ascii=False,indent=2))
            verify(temp,stop)
            core.check_cancel(stop)
            if dest.exists():raise ValueError("Имя резервной копии уже занято")
            temp.rename(dest);progress(1,"Резервная копия проверена");return dest
        finally:
            if temp:temp.unlink(missing_ok=True)

def verify(path,stop=None):
    core.check_cancel(stop)
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(names)!=3 or set(names)!=set(FILES)|{"manifest.json"}:raise ValueError("Неизвестный состав резервной копии")
        if any(z.getinfo(n).file_size>MAX_BYTES for n in names) or z.getinfo("manifest.json").file_size>64*1024:raise ValueError("Слишком большой файл резервной копии")
        manifest=json.loads(z.read("manifest.json"))
        if not isinstance(manifest,dict) or manifest.get("schema")!=1 or not isinstance(manifest.get("files"),dict) or set(manifest["files"])!=set(FILES):raise ValueError("Некорректный манифест")
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name in FILES:
                core.check_cancel(stop)
                row=manifest["files"][name]
                with z.open(name) as src,(root/name).open("wb") as dst:actual=digest_stream(src,stop,dst)
                if actual!=row:raise ValueError("Контрольная сумма не совпадает: "+name)
            if not isinstance(json.loads((root/"settings.json").read_text(encoding="utf-8")),dict):raise ValueError("Некорректные настройки")
            con=sqlite3.connect(root/"history.sqlite3")
            try:
                if con.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("Повреждена база истории")
            finally:con.close()
        return manifest
