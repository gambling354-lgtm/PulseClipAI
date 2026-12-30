"""Create the exact Windows x64 update package from a verified PyInstaller onedir build.
No upload or network access. Run in Windows CI after the packaged smoke test.
"""
import argparse,hashlib,json,shutil,struct,zipfile
from pathlib import Path
from pulseclip import __version__,update_bundle

ROOT=Path(__file__).resolve().parent
def sha(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()
def pe_x64(p):
    with p.open("rb") as f:
        if f.read(2)!=b"MZ":raise ValueError(f"{p.name}: not a PE")
        f.seek(60);at=struct.unpack("<I",f.read(4))[0]
        if at>16*1024*1024:raise ValueError("Invalid PE header")
        f.seek(at)
        if f.read(4)!=b"PE\0\0" or f.read(2)!=b"\x64\x86":raise ValueError(f"{p.name}: not Windows x64")
def build(dist,stage,out,repo):
    dist=Path(dist).resolve();stage=Path(stage).resolve();out=Path(out).resolve()
    if stage.exists() or stage==out or stage==dist or dist in stage.parents:raise ValueError("Stage must be a new separate folder")
    for exe in ("PulseClipAI.exe","PulseClipWorker.exe"):pe_x64(dist/exe)
    if not (dist/"_internal").is_dir():raise ValueError("Missing shared PyInstaller runtime")
    feed=f"https://github.com/{repo}/releases/latest/download/release_feed.json"
    if not update_bundle.github_release_repo(feed):raise ValueError("Invalid GitHub repository")
    stage.mkdir(parents=True)
    shutil.copytree(dist,stage/"app")
    (stage/"app"/"release_channel.json").write_text(json.dumps({"product":"PulseClip AI","feed":feed},indent=2),encoding="utf-8")
    (stage/"installer").mkdir()
    for name in ("setup_worker.ps1","setup_gui.ps1","uninstall.ps1","rollback.ps1","pulseclip.ico","pulseclip.png","audio_model_runner.py","install_audio_model.ps1"):
        shutil.copy2(ROOT/"installer"/name,stage/"installer"/name)
    for name in ("Install_or_Update.bat","Install_Audio_Model.bat","Restore_Previous_Version.bat","README.md","CHANGELOG.md"):
        shutil.copy2(ROOT/name,stage/name)
    files={p.relative_to(stage).as_posix():p for p in stage.rglob("*") if p.is_file()}
    manifest={"product":"PulseClip AI","version":__version__,"kind":"windows-x64","files":{k:sha(p) for k,p in sorted(files.items())}}
    out.mkdir(parents=True,exist_ok=True)
    archive=out/f"PulseClipAI_v{__version__}_Windows_x64.zip"
    if archive.exists():raise FileExistsError(archive)
    with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for k,p in sorted(files.items()):z.write(p,"PulseClipAI/"+k)
        z.writestr("PulseClipAI/release_manifest.json",json.dumps(manifest,ensure_ascii=False))
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:raise ValueError("Corrupt release archive")
    update_bundle.inspect(archive,"0.0.0")
    data={"product":"PulseClip AI","version":__version__,"kind":"windows-x64","archive":archive.name,"sha256":sha(archive),"size":archive.stat().st_size}
    (out/"release_feed.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    print(archive,archive.stat().st_size,"bytes; validated",len(files),"files")
    return archive
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--dist",required=True);p.add_argument("--stage",required=True);p.add_argument("--out",required=True);p.add_argument("--repo",required=True)
    a=p.parse_args();build(a.dist,a.stage,a.out,a.repo)
