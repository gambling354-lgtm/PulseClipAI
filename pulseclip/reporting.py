"""Local machine-readable export manifests without transcripts or absolute source paths."""
from pathlib import Path
import json, tempfile, time
def write_report(dest,source,clips,outputs,combined=False):
    p=Path(dest);p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():raise ValueError("Отчёт уже существует")
    data={"schema":1,"created":time.strftime("%Y-%m-%dT%H:%M:%S%z"),"source":Path(source).name,"combined":bool(combined),
          "clips":[{"start":c.start,"end":c.end,"score":c.score,"category":c.category,"favorite":c.favorite,"rating":c.rating} for c in clips],
          "outputs":[{"name":Path(x).name,"bytes":Path(x).stat().st_size} for x in outputs]}
    tmp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=p.parent,delete=False) as f:
            tmp=Path(f.name);json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
        if p.exists():raise ValueError("Отчёт уже существует")
        tmp.rename(p);return p
    finally:
        if tmp:tmp.unlink(missing_ok=True)
