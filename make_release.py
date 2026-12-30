"""Build integrity-manifested source release + optional HTTPS feed metadata.
Usage: python make_release.py --out ../releases
Host both produced files on the same HTTPS origin. No upload is performed.
"""
from pathlib import Path
import argparse,hashlib,json,zipfile
from pulseclip import __version__
from pulseclip.update_bundle import inspect
def build(root,out):
    out.mkdir(parents=True,exist_ok=True)
    blocked={".git","__pycache__",".venv","dist","build","buildenv312","userdata","cache"}
    files={p.relative_to(root).as_posix():p for p in root.rglob("*")
           if p.is_file() and not p.is_symlink() and not any(x in blocked for x in p.relative_to(root).parts)
           and p.name!="release_manifest.json" and p.suffix not in (".zip",".pyc",".tmp",".sqlite3")}
    manifest={"product":"PulseClip AI","version":__version__,"files":{k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in sorted(files.items())}}
    name="PulseClipAI_v"+".".join(__version__.split(".")[:2])+"_Windows.zip"
    target=out/name
    if target.exists():raise FileExistsError(target)
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED,compresslevel=7) as z:
        for k,p in sorted(files.items()):z.write(p,"PulseClipAI/"+k)
        z.writestr("PulseClipAI/release_manifest.json",json.dumps(manifest,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(target) as z:
        assert z.testzip() is None
    inspect(target,"0.0.0")
    feed={"product":"PulseClip AI","version":__version__,"archive":name,
          "size":target.stat().st_size,"sha256":hashlib.sha256(target.read_bytes()).hexdigest()}
    (out/"release_feed.json").write_text(json.dumps(feed,indent=2)+"\n",encoding="utf-8")
    print(target.resolve(),target.stat().st_size,len(files),"files")
    return target
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);a=p.parse_args()
    build(Path(__file__).resolve().parent,Path(a.out).resolve())
