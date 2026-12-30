"""Reproducible, silent synthetic player-KDA integration test. No match download.
python verify_studio.py [--hd]
"""
import os, sys, tempfile, time
from pathlib import Path
with tempfile.TemporaryDirectory() as td:
    os.environ["LOCALAPPDATA"]=td
    from pulseclip import playerkills,core
    from pulseclip.studio_process import Job
    hd="--hd" in sys.argv
    w,h,fps,d=(1920,1080,60,34) if hd else (960,540,10,76)
    source=Path(td)/"test.mkv"
    if hd:
        vf="drawbox=x=1530:y=50:w=230:h=85:color=0x141414:t=fill,drawtext=text='2/1/5':fontsize=44:fontcolor=white:x=1550:y=65:enable='lt(t,10)',drawtext=text='3/1/5':fontsize=44:fontcolor=white:x=1550:y=65:enable='between(t,10,21.99)',drawtext=text='4/1/6':fontsize=44:fontcolor=white:x=1550:y=65:enable='gte(t,22)'"
        expected=[10,22];roi=(.80,.052,.095,.075);pattern="testsrc2"
    else:
        vf=",".join(f"drawtext=text='{txt}':fontsize=32:fontcolor=white:x=770:y=45:enable='{when}'" for txt,when in [("0/0/0","lt(t,12)"),("1/0/0","between(t,12,19.99)"),("2/0/1","between(t,20,64.99)"),("3/0/1","gte(t,65)")])
        expected=[12,20,65];roi=(.795,.07,.13,.09);pattern="color=c=0x172635"
    video=f"{pattern}{':' if '=' in pattern else '='}s={w}x{h}:r={fps}:d={d}"
    core.run(core.ffmpeg("-f","lavfi","-i",video,"-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-vf",vf,"-map","0:v","-map","1:a","-map","2:a","-metadata:s:a:0","title=Game","-metadata:s:a:1","title=Mic","-c:v","libx264","-preset","ultrafast","-threads","4","-c:a","aac","-t",d,source),timeout=300)
    def wait(j):
        while True:
            e=j.events.get(timeout=180)
            if e["kind"] in ("done","cancel","error"):
                assert j.finished.wait(5)
                return e
    loaded=wait(Job({"kind":"load","path":str(source)}))["data"]
    discovered=playerkills.discover(core.Media(**loaded["media"]))
    assert discovered is not None, "K/D/A automatic discovery failed"
    roi=discovered
    payload={"kind":"analyze","media":loaded["media"],"identity":loaded["identity"],"mode":"ocr","roi":roi,"cache":False}
    ev=wait(Job(payload));assert ev["kind"]=="done",ev
    found=[t for c in ev["data"]["clips"] for t in c["score_details"]["times"]]
    assert found==expected,(found,expected)
    print("Found",found,"stats",ev["data"]["stats"])
    j=Job(payload);time.sleep(.4);j.cancel()
    ev=wait(j);assert ev["kind"]=="cancel",ev
    print("Cancellation: OK")
