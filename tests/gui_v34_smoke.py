"""Actual Tk GUI smoke test on an available display. Only synthetic media."""
import os,sys,time,tempfile,tkinter as tk
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as td:
    os.environ["LOCALAPPDATA"]=td
    from pulseclip import studio,core,storage
    from pulseclip.cache import fingerprint
    root=tk.Tk();app=studio.Studio(root)
    def unexpected_dialog(title,msg,**kw):raise RuntimeError(f"Unexpected dialog: {title}: {msg}")
    studio.messagebox.showerror=unexpected_dialog;studio.messagebox.showinfo=unexpected_dialog
    def mark(text):print(text,flush=True)
    mark("GUI launched")
    def until(pred,timeout=60):
        start=time.monotonic()
        while not pred():
            if time.monotonic()-start>timeout:raise RuntimeError("timeout: "+app.status.get())
            root.update();time.sleep(.012)
        root.update()
    def descendant(w,cls):
        for x in w.winfo_children():
            if isinstance(x,cls):yield x
            yield from descendant(x,cls)
    def button(win,text):
        return next(x for x in descendant(win,studio.ttk.Button) if x.cget("text")==text)
    def dialog():
        return next(x for x in root.winfo_children() if isinstance(x,tk.Toplevel))
    until(lambda:not app.job);mark("Startup complete")
    path=Path(td)/"test.mkv"
    core.run(core.ffmpeg("-y","-f","lavfi","-i","testsrc2=size=640x360:rate=15:duration=12","-f","lavfi","-i","sine=frequency=250:duration=12","-f","lavfi","-i","sine=frequency=550:duration=12","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-threads","2","-c:a","pcm_s16le",path),None)
    app.load(str(path));until(lambda:app.media is not None and not app.job);mark("Loaded recording")
    app.save_list([core.Clip(1,8,90,["Синтетический тест"],score_details={"player_kills":2,"times":[3,6],"event_counts":[1,1]}),core.Clip(9,11,80,["Тестовая реакция"],category="Кандидат • реакция")],0)
    until(lambda:not app.job);assert len(app.clips)==2;mark("Saved clips")
    app.game.set("1: "+app.media.audio[0]["title"]);app.mic.set("2: "+app.media.audio[1]["title"])
    app.edit_bounds(0,1.5,8);assert app.clips[0].start==1.5
    app.undo_edit();root.update();assert app.clips[0].start==1
    app.redo_edit();root.update();assert app.clips[0].start==1.5
    app.undo_edit();root.update();assert app.clips[0].start==1
    mark("Draft trim undo/redo")
    app.at.set("5");app.split_at_cursor();until(lambda:not app.job)
    assert len(app.clips)==3 and app.clips[0].end==5 and app.clips[1].start==5;mark("Split")
    app.undo_edit();until(lambda:not app.job);assert len(app.clips)==2
    app.redo_edit();until(lambda:not app.job);assert len(app.clips)==3;mark("Undo/redo")
    app.choose_collection(True);win=dialog()
    tree=next(descendant(win,studio.ttk.Treeview));tree.selection_set(("0","1"));button(win,"Объединить").invoke()
    until(lambda:not app.job);assert len(app.clips)==2 and app.clips[0].end==8;mark("Merged")
    app.caption_dialog();win=dialog();body=next(descendant(win,tk.Text))
    body.insert("1.0","0.1 | 2.0 | Тестовая строка")
    button(win,"Сохранить субтитры").invoke();until(lambda:not app.job)
    assert app.clips[0].segments[0]["text"]=="Тестовая строка";mark("Captions")
    app.vertical_dialog();win=dialog();until(lambda:not app.job and any(hasattr(x,"image") for x in descendant(win,tk.Label)))
    button(win,"Сохранить для клипа").invoke();until(lambda:not app.job)
    assert app.clips[0].framing_edited;mark("Vertical frame")
    app.request_waveforms();until(lambda:not app.job)
    assert len(app.timeline.waveforms)==2 and app.timeline.winfo_width()>800;mark("Waveforms")
    root.geometry("1440x900");root.update()
    print("Preview area",app.preview_host.winfo_width(),app.preview_host.winfo_height(),"canvas",app.canvas.winfo_width(),app.canvas.winfo_height(),flush=True)
    app.explicit_preview()
    try:until(lambda:app.photo is not None,timeout=15)
    except RuntimeError:
        while not app.logq.empty():print(app.logq.get_nowait(),flush=True)
        if len(sys.argv)>1:
            import subprocess
            subprocess.run(["import","-window",hex(root.winfo_id()),sys.argv[1]],check=False)
        raise
    root.geometry("1440x900");root.update();time.sleep(.35);root.update()
    if len(sys.argv)>1:
        import subprocess
        subprocess.run(["import","-window",hex(root.winfo_id()),sys.argv[1]],check=True)
    root.geometry("1120x780");root.update();assert app.preview_host.winfo_height()>120;root.geometry("1440x900");root.update()
    assert app.timeline.winfo_width()>800
    import shutil
    second=Path(td)/"test2.mkv";shutil.copy2(path,second)
    storage.remember(str(second.resolve()),[core.Clip(1,3,80,["Тест"])])
    app.history();until(lambda:not app.job);win=dialog()
    box=next(descendant(win,tk.Listbox));box.selection_set(0,"end")
    button(win,"Собрать из выбранных записей").invoke();until(lambda:not app.job);win=dialog()
    button(win,"Автоподбор").invoke();until(lambda:not app.job)
    ct=next(descendant(win,studio.ttk.Treeview));assert len(ct.selection())>=2
    win.destroy();mark("Cross-recording compilation selection")
    app.mixer_dialog();win=dialog()
    button(win,"Сохранить").invoke();assert app.prefs["game_gain"]==75;mark("Mixer dialog")
    app.tree.selection_set("0");app.select()
    original_play=app.play;played=[]
    app.play=lambda:played.append(True)
    app.preview_mix();until(lambda:not app.job)
    assert app.mix_proxy and Path(app.mix_proxy[1]).is_file() and played
    app.play=original_play;mark("Mix proxy through GUI")
    app.target_dialog();win=dialog();until(lambda:not app.job)
    canvas=next(descendant(win,tk.Canvas));canvas.event_generate("<Button-1>",x=150,y=80);root.update()
    button(win,"Сохранить цель для экспорта 9:16").invoke();until(lambda:not app.job)
    assert app.clips[0].framing.get("target");mark("Track target selection")
    app.obs_list();until(lambda:not app.job);win=dialog()
    assert button(win,"Анализ выбранных");win.destroy();mark("Persistent queue dialog")
    app.close();until(lambda:app.closed)
    print("GUI: load, full-width timeline, split, undo, redo, merge, caption editing, vertical preview, two waveforms, resize, close OK")
