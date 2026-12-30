"""Standalone real FFmpeg smoke, writes synthetic data only in a temporary directory."""
import os,tempfile,threading,subprocess,sys
from pathlib import Path
from unittest.mock import patch
with tempfile.TemporaryDirectory() as d:
    root=Path(d);os.environ["LOCALAPPDATA"]=str(root/"appdata");os.environ["XDG_DATA_HOME"]=str(root/"appdata")
    from pulseclip import core,reelpack,compilation,jobs
    from pulseclip.cache import fingerprint
    src=root/"synthetic.mkv"
    core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=60","-f","lavfi","-i","sine=frequency=440:sample_rate=48000","-t","5","-c:v","libx264","-preset","ultrafast","-c:a","aac",src))
    items=[compilation.Item(str(src),tuple(fingerprint(src)),core.Clip(i,i+1.5,90,[])) for i in (0,2)]
    plan=reelpack.plan(items,1.8,2);out=root/"reels";stop=threading.Event()
    real=compilation.render
    def first(*a,**kw):
        result=real(*a,**kw);stop.set();return result
    with patch.object(compilation,"render",side_effect=first):
        try:reelpack.render(items,plan,out,nvenc=False,stop=stop,verify_decode=True,resolution="1080",fps=60,log=print)
        except core.Cancelled:print("Cancelled after first real reel")
        else:raise AssertionError("Cancellation not honored")
    a=out/"reel_01.mp4";b=out/"reel_02.mp4"
    assert a.is_file() and not b.exists()
    before=(jobs.hash_file(a),a.stat().st_mtime_ns)
    subprocess.run([sys.executable,"-m","pulseclip","--resume-pack",str(out)],check=True)
    assert before==(jobs.hash_file(a),a.stat().st_mtime_ns)
    assert b.is_file()
    subprocess.run([sys.executable,"-m","pulseclip","--check-exports",str(a),str(b)],check=True)
    print("PASS: real interruption, resume, first reel byte-identical with unchanged mtime, second rendered, technical QC both.")
