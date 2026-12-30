"""Run on an available desktop: python tests/gui_studio_smoke.py path/to/synthetic.mkv
Uses temp state and export directory; no user recordings modified.
"""
import os, sys, time, tempfile, tkinter as tk
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as td:
    os.environ["LOCALAPPDATA"]=td
    from pulseclip import studio, core
    root=tk.Tk();app=studio.Studio(root);gaps=[];last=time.monotonic();tick_id=None
    def tick():
        global last, tick_id
        now=time.monotonic();gaps.append(now-last);last=now
        if not app.closed:tick_id=root.after(30,tick)
    tick_id=root.after(30,tick)
    def until(pred,timeout=90):
        deadline=time.monotonic()+timeout
        while not pred():
            if time.monotonic()>deadline:raise RuntimeError("Timeout: "+app.status.get())
            root.update();time.sleep(.01)
    until(lambda:not app.job);app.load(sys.argv[1]);until(lambda:app.media is not None)
    until(lambda:app.photo is not None)
    app.at.set("12");app.calibrate();until(lambda:not app.job)
    windows=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel)]
    assert windows,"Calibration window missing"
    win=windows[-1];canvas=next(w for w in win.winfo_children() if isinstance(w,tk.Canvas))
    root.update();pw,ph=int(canvas["width"]),int(canvas["height"])
    x,y,w,h=(.795,.07,.13,.09)
    canvas.event_generate("<ButtonPress-1>",x=int(x*pw),y=int(y*ph))
    canvas.event_generate("<B1-Motion>",x=int((x+w)*pw),y=int((y+h)*ph))
    canvas.event_generate("<ButtonRelease-1>",x=int((x+w)*pw),y=int((y+h)*ph))
    next(b for b in win.winfo_children() if isinstance(b,studio.ttk.Button) and b["text"]=="Сохранить область").invoke()
    assert app.roi and app.prefs["roi_profiles"],app.status.get()
    app.mode.set(list(studio.MODES)[1]);app.analyze()
    for _ in range(10):
        root.geometry("1120x760");root.update();time.sleep(.03)
        root.geometry("1920x1080");root.update();time.sleep(.03)
    until(lambda:not app.job,timeout=150)
    assert sum(c.score_details["player_kills"] for c in app.clips)==3,(app.status.get(),app.clips)
    app.tree.selection_set("0");app.select()
    until(lambda:app.preview_job is None and not app.preview_after)
    app.start.set("10");app.end.set("12");app.save_bounds();until(lambda:not app.job)
    assert app.clips[0].start==10 and app.clips[0].end==12
    app.tree.selection_set("0");app.rate_clip(1);until(lambda:not app.job)
    assert app.clips[0].rating==1
    app.output.set(td+"/exports");app.export(False);until(lambda:not app.job,timeout=180)
    files=list(Path(td,"exports").glob("*.mp4"));assert len(files)==1,app.status.get()
    m=core.probe(files[0]);assert (m.width,m.height,round(m.fps))==(1080,1920,60)
    print("GUI load / preview / OCR / resize / edit / export:",app.status.get())
    print("UI heartbeat max interval %.3fs; samples %s"%(max(gaps),len(gaps)))
    if tick_id:root.after_cancel(tick_id)
    app.close();until(lambda:app.closed)
    from pulseclip import studio_prefs
    assert "960x540" in studio_prefs.load()["roi_profiles"]
