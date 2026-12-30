"""Short, cached, locally rendered sound-mix proxy; never alters the source."""
import hashlib,json,tempfile,os
from pathlib import Path
from . import core, editing
from .cache import fingerprint

def render(m,a,b,game,mic,cfg,root,stop,progress):
    core.validate_clip(m,a,b)
    if b-a>180:raise ValueError("Предпросмотр микса: выделите клип до 3 минут")
    tracks=list(dict.fromkeys(t for t in (game,mic) if t is not None))
    if not tracks or any(type(t) is not int or not 0<=t<len(m.audio) for t in tracks):raise ValueError("Выберите аудиодорожки")
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    identity=fingerprint(m.path)
    gains=(cfg["game_gain"]/100,cfg["mic_gain"]/100);profile=cfg["audio_profile"]
    key=hashlib.sha256(json.dumps([identity,a,b,tracks,gains,profile, mic,"proxy-v1"]).encode()).hexdigest()
    dest=root/(key+".mp4")
    if dest.exists():
        try:
            info=core.probe(dest,stop)
            if info.audio and abs(info.duration-(b-a))<.4:
                os.utime(dest,None);return str(dest)
        except core.MediaError:pass
    with tempfile.NamedTemporaryFile(dir=root,suffix=".mp4",delete=False) as handle:tmp=Path(handle.name)
    try:
        args=core.ffmpeg("-y","-ss",a,"-i",m.path,"-t",b-a,"-map","0:v:0","-vf","scale=-2:480,fps=30","-c:v","libx264","-preset","ultrafast","-crf","25","-threads","3","-pix_fmt","yuv420p")
        if len(tracks)==2:
            args+=["-filter_complex_threads","2","-filter_complex",editing.audio_filter(tracks,*gains,profile,duration=b-a),"-map","[a]"]
        else:
            t=tracks[0];gain=gains[1] if t==mic else gains[0]
            filt=editing.single_audio_filter(profile,t==mic,gain) or f"volume={gain},alimiter=limit=0.95:level=0"
            args+=["-map",f"0:a:{t}","-af","aresample=async=1:first_pts=0,"+filt]
        progress(.1,"Создаём прокси микса • 480p/30 FPS")
        core.run(args+["-c:a","aac","-b:a","160k","-movflags","+faststart",str(tmp)],stop,timeout=240)
        info=core.probe(tmp,stop)
        if not info.audio or abs(info.duration-(b-a))>.4:raise core.MediaError("Проверка прокси не пройдена")
        if fingerprint(m.path)!=identity:raise ValueError("Исходник изменился")
        core.check_cancel(stop);tmp.replace(dest)
        # Keep at most eight recent proxies, tolerate files in use by Windows VLC.
        for p in sorted(root.glob("*.mp4"),key=lambda p:p.stat().st_mtime,reverse=True)[8:]:
            try:p.unlink()
            except OSError:pass
        progress(1,"Микс готов");return str(dest)
    finally:tmp.unlink(missing_ok=True)
