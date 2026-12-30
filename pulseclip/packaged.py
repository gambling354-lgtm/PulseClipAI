"""Checked before installer publishes the working app folder/shortcuts."""
import json, sys, time, shutil
from . import core, diagnostics
from .studio_process import Job

def self_test():
    if sys.stdout is not None and hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    for name in ("ffmpeg","ffprobe","ffplay","tesseract"):
        path=core.binary(name)
        core.run([path,"--version" if name=="tesseract" else "-version"],timeout=20)
        print(name+": OK",flush=True)
    langs=core.run([core.binary("tesseract"),"--list-langs"],timeout=10).decode("utf-8","replace").splitlines()
    if "eng" not in langs:raise RuntimeError("Tesseract English data missing")
    # Test the actual secondary executable with stdin/stdout, not just imports.
    j=Job({"kind":"ping"})
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        try:e=j.events.get(timeout=.25)
        except Exception:continue
        if e["kind"]=="done":
            if e["data"].get("pong") is not True:raise RuntimeError("Invalid worker response")
            if not j.finished.wait(5):raise RuntimeError("Worker did not exit")
            if j.process.returncode!=0:raise RuntimeError("Worker exit failure")
            print("Worker subprocess protocol: OK",flush=True);break
        if e["kind"]=="error":raise RuntimeError(e["data"])
    else:
        j.cancel();raise RuntimeError("Worker did not answer")
    print(diagnostics.hardware_status())
    print("PACKAGED SELF TEST OK",flush=True)
