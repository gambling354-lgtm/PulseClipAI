"""Local history information and filtering. Only stat files, never decode footage."""
from __future__ import annotations
import json
from pathlib import Path
from . import storage

def list_rows(query="",status="all",only_approved=False):
    if status not in ("all","present","missing","changed","unavailable"):raise ValueError("Неизвестный фильтр")
    query=query.casefold().strip();out=[]
    for path,size,mtime,body,updated in storage.history():
        if query and query not in path.casefold():continue
        try:
            p=Path(path);s=p.stat()
            state="missing" if not p.is_file() else "present" if (size,mtime)==(s.st_size,s.st_mtime_ns) else "changed"
        except FileNotFoundError:state="missing"
        except OSError:state="unavailable"
        if status!="all" and state!=status:continue
        try:
            clips=json.loads(body)
            if not isinstance(clips,list):raise ValueError("История повреждена")
            clips=[c for c in clips if isinstance(c,dict)]
        except (ValueError,TypeError):clips=[]
        approved=sum(c.get("rating")==1 for c in clips)
        if only_approved and not approved:continue
        out.append({"path":path,"size":size,"updated":updated,"clips":len(clips),"approved":approved,"favorites":sum(bool(c.get("favorite")) for c in clips),"status":state})
    return out
