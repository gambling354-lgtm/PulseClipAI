"""Low-memory source-time waveform envelope, audio only."""
from __future__ import annotations
import numpy as np
from . import core
RATE=8000
HZ=5
def scan(media,track,stop,progress,cache=None):
    if track is None:return []
    if not 0<=track<len(media.audio):raise ValueError("Нет дорожки")
    key=["studio-waveform-v1",track,HZ]
    value=cache.get(key) if cache else None
    if isinstance(value,list):progress(1);return value
    args=core.ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-sn","-dn","-ac","1","-af",
                     f"aresample={RATE}:async=1:first_pts=0,apad=whole_dur={media.duration:.6f}",
                     "-t",media.duration,"-ar",RATE,"-f","s16le","pipe:1")
    out=[];step=RATE//HZ
    for raw in core.pipe_blocks(args,RATE*2*5,stop):
        x=np.frombuffer(raw[:len(raw)//2*2],dtype="<i2").astype(np.int32)
        if len(x)%step:x=np.pad(x,(0,step-len(x)%step))
        if len(x):
            peak=np.max(np.abs(x.reshape(-1,step)),axis=1)/32768.
            out.extend(np.round(peak,3).tolist())
        progress(min(1,len(out)/HZ/media.duration))
    if cache:cache.put(key,out)
    return out
