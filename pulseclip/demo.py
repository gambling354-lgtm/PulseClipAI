"""Generate an original, non-game diagnostic recording with artificial signal bursts."""
import uuid
from pathlib import Path
from . import core
def create(dest,stop=None):
    dest=Path(dest).resolve(); dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists():
        try:
            core.probe(dest,stop); return dest
        except core.MediaError: raise core.MediaError("Существующая тестовая запись повреждена; удалите её вручную")
    tmp=dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.tmp.mkv")
    # Two distinct bursts mark possible action and microphone reaction; not music or game audio.
    v="color=c=0x171322:s=640x360:r=30:d=36"
    g="aevalsrc=0.01*sin(2*PI*440*t)+0.4*sin(2*PI*440*t)*between(t\\,8\\,12):s=48000:d=36"
    m="aevalsrc=0.01*sin(2*PI*880*t)+0.5*sin(2*PI*880*t)*between(t\\,24\\,28):s=48000:d=36"
    video="drawbox=x=80:y=80:w=480:h=200:color=0x9b6aff:t=fill:enable='between(t,8,12)',drawbox=x=150:y=80:w=340:h=200:color=0x805ac0:t=fill:enable='between(t,24,28)'"
    try:
        core.run(core.ffmpeg("-y","-f","lavfi","-i",v,"-f","lavfi","-i",g,"-f","lavfi","-i",m,
          "-filter_complex",f"[0:v]{video}[v];[1:a]asplit=2[g1][g2];[2:a]asplit=2[m1][m2];[g1][m1]amix=inputs=2:normalize=1[mix]",
          "-map","[v]","-map","[mix]","-map","[g2]","-map","[m2]","-metadata:s:a:0","title=Mix",
          "-metadata:s:a:1","title=Game test","-metadata:s:a:2","title=Mic test","-c:v","libx264","-preset","ultrafast","-c:a","aac",str(tmp)),stop)
        core.check_cancel(stop)
        if dest.exists(): raise core.MediaError("Тестовая запись уже создана другим процессом")
        tmp.rename(dest); return dest
    finally: tmp.unlink(missing_ok=True)
