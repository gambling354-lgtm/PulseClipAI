"""Atomic local feature cache. Keys depend on source identity and analysis schema."""
from __future__ import annotations
import hashlib, json, os, tempfile, time
from pathlib import Path
CACHE_SCHEMA=4
def fingerprint(path):
    p=Path(path).resolve(); s=p.stat()
    # Read a few bytes at either end for stronger identity than mtime alone.
    with p.open("rb") as f:
        head=f.read(4096)
        f.seek(max(0,s.st_size-4096)); tail=f.read(4096)
    return [str(p),s.st_size,s.st_mtime_ns,hashlib.sha256(head+tail).hexdigest()]
class FeatureCache:
    def __init__(self,root,source,max_bytes=100*1024*1024):
        self.root=Path(root); self.source=Path(source); self.identity=fingerprint(source)
        self.max_bytes=max_bytes
    def _path(self,key):
        h=hashlib.sha256(json.dumps([CACHE_SCHEMA,self.identity,key],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        return self.root/(h+".json")
    def current(self):
        try:return fingerprint(self.source)==self.identity
        except OSError:return False
    def get(self,key):
        if not self.current(): return None
        p=self._path(key)
        try:
            val=json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(val,dict) or val.get("schema")!=CACHE_SCHEMA: return None
            try:os.utime(p,None)
            except OSError:pass
            return val["value"]
        except (OSError,ValueError,TypeError,KeyError):return None
    def put(self,key,value):
        if not self.current(): return False
        p=self._path(key); tmp=None
        try:
            self.root.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=self.root,delete=False,suffix=".tmp") as f:
                tmp=Path(f.name); json.dump({"schema":CACHE_SCHEMA,"value":value},f,ensure_ascii=False,allow_nan=False,separators=(",",":"))
            tmp.replace(p); self.prune(); return True
        except (OSError,ValueError,TypeError):return False
        finally:
            if tmp:
                try:tmp.unlink(missing_ok=True)
                except OSError:pass
    def delete(self,key):
        """Remove one entry belonging to this unchanged source only."""
        if not self.current():return False
        try:self._path(key).unlink(missing_ok=True);return True
        except OSError:return False
    def prune(self):
        files=[]
        for p in self.root.glob("*.json"):
            try:
                s=p.stat();files.append((s.st_mtime,s.st_size,p))
            except OSError:pass
        total=sum(x[1] for x in files)
        for _,size,p in sorted(files):
            if total<=self.max_bytes:break
            try:p.unlink();total-=size
            except OSError:pass
    @staticmethod
    def clear(root):
        n=0
        for p in Path(root).glob("*.json"):
            try:p.unlink();n+=1
            except OSError:pass
        return n
