"""Optional local reference-audio matching. No sound assets bundled or fetched.
Spectral similarity is evidence, not confirmation of a game event.
"""
from __future__ import annotations
import array, math, sys
from pathlib import Path
try:
    import numpy as _np
except ImportError:
    _np=None
RATE=4096
FRAME=256
STEP=FRAME/RATE
EDGES=(1,3,5,8,12,17,24,33,45,61,83,110,129)
EXT={".wav",".mp3",".ogg",".flac",".m4a",".aac",".opus",".mp4",".mkv",".webm"}
WINDOW=tuple(.5-.5*math.cos(2*math.pi*i/(FRAME-1)) for i in range(FRAME))
REVERSE=tuple(int(f"{i:08b}"[::-1],2) for i in range(FRAME))
TWIDDLES={n:tuple(complex(math.cos(-2*math.pi*k/n),math.sin(-2*math.pi*k/n)) for k in range(n//2)) for n in (2,4,8,16,32,64,128,256)}
def _power(samples):
    if _np is not None:
        z=_np.fft.rfft(_np.asarray(samples,dtype=float)*WINDOW)
        return (z.real*z.real+z.imag*z.imag).tolist()
    a=[complex(samples[j]*WINDOW[j]) for j in REVERSE]
    n=2
    while n<=FRAME:
        half=n//2; ws=TWIDDLES[n]
        for base in range(0,FRAME,n):
            for i,w in enumerate(ws):
                k=base+i;u=a[k];v=a[k+half]*w
                a[k]=u+v;a[k+half]=u-v
        n*=2
    return [v.real*v.real+v.imag*v.imag for v in a[:129]]
def fingerprint(samples):
    if len(samples)!=FRAME or sum(v*v for v in samples)/FRAME<35**2:return [0.]*12
    power=_power(samples)
    bands=[math.sqrt(sum(power[a:b])) for a,b in zip(EDGES,EDGES[1:])]
    norm=math.sqrt(sum(x*x for x in bands))
    return [round(x/norm,4) for x in bands] if norm>0 else [0.]*12
def decode(path,track=None,stop=None,progress=lambda p:None,limit=None,duration=None):
    from . import core
    args=["-i",str(path),"-map",f"0:a:{track if track is not None else 0}","-vn","-ac","1","-af",f"aresample={RATE}:async=1:first_pts=0","-ar",str(RATE)]
    if limit is not None:args+=["-t",str(limit)]
    frames=[]
    for b in core.pipe_blocks(core.ffmpeg(*args,"-f","s16le","pipe:1"),FRAME*2,stop):
        if len(b)!=FRAME*2:break
        a=array.array("h");a.frombytes(b)
        if sys.byteorder!="little":a.byteswap()
        frames.append(fingerprint(a))
        if duration and len(frames)%256==0:progress(min(1,len(frames)*STEP/duration))
    return frames
def similarity(a,b):
    return sum(x*y for x,y in zip(a,b))
def voiced(frames):
    return [i for i,f in enumerate(frames) if any(f)]
def match_frames(source,reference,threshold=.91,stop=None,max_hits=40):
    """Amplitude-invariant matching on a 62.5ms grid; coarse prefilter then full check."""
    from . import core
    idx=voiced(reference)
    if len(reference)<8 or len(reference)>int(12/STEP)+1 or len(idx)<6:return []
    if len(source)<len(reference):return []
    anchors=list(dict.fromkeys(idx[round(i*(len(idx)-1)/3)] for i in range(4)))
    hits=[]
    count=len(source)-len(reference)+1
    if _np is not None:
        # Chunked vectorized spectral matching. Memory is independent of total recording
        # length except the input fingerprints; never allocate a full sliding-window matrix.
        src=_np.asarray(source,dtype=float);ref=_np.asarray(reference,dtype=float)
        for begin in range(0,count,2048):
            core.check_cancel(stop)
            starts=_np.arange(begin,min(begin+2048,count))
            quick=_np.zeros(len(starts))
            for i in anchors:quick+=_np.einsum("ij,j->i",src[starts+i],ref[i])
            starts=starts[quick/len(anchors)>=threshold-.10]
            if not len(starts):continue
            total=_np.zeros(len(starts));covered=_np.zeros(len(starts),dtype=int)
            for i in idx:
                sim=_np.einsum("ij,j->i",src[starts+i],ref[i])
                total+=sim;covered+=sim>=threshold-.10
            scores=total/len(idx)
            good=(scores>=threshold)&(covered/len(idx)>=.72)
            hits.extend((int(start),float(score)) for start,score in zip(starts[good],scores[good]))
    else:
        for start in range(count):
            if start%512==0:core.check_cancel(stop)
            quick=sum(similarity(source[start+i],reference[i]) for i in anchors)/len(anchors)
            if quick<threshold-.10:continue
            sims=[similarity(source[start+i],reference[i]) for i in idx]
            score=sum(sims)/len(sims);coverage=sum(s>=threshold-.10 for s in sims)/len(sims)
            if score>=threshold and coverage>=.72:hits.append((start,score))
    chosen=[];gap=max(int(2/STEP),int(len(reference)*.7))
    for start,score in sorted(hits,key=lambda x:(-x[1],x[0])):
        if all(abs(start-p[0])>=gap for p in chosen):
            chosen.append((start,score))
            if len(chosen)>=max_hits:break
    return sorted([(round((start+len(reference)/2)*STEP,3),round(min(1,score),4)) for start,score in chosen])
def search(media,track,folder,stop=None,progress=lambda p,s:None,log=lambda s:None,cache=None,threshold=.91):
    from . import core
    path=Path(folder)
    if not path.is_dir():raise core.MediaError("Папка звуковых примеров не найдена")
    examples=sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in EXT)[:12]
    if not examples:return []
    key=["sound_fingerprint_v2",track]
    frames=cache.get(key) if cache else None
    if not isinstance(frames,list) or (frames and not isinstance(frames[0],list)):
        progress(0,"Звуковые примеры • анализ дорожки")
        frames=decode(media.path,track,stop,lambda p:progress(p*.68,"Звуковые примеры • анализ дорожки"),duration=media.duration)
        if cache:cache.put(key,frames)
    out=[]
    for i,example in enumerate(examples):
        core.check_cancel(stop)
        progress(.68+.32*i/len(examples),"Поиск звука: "+example.stem[:50])
        try:
            ref=decode(example,stop=stop,limit=12.2)
            if not 8<=len(ref)<=int(12/STEP) or len(voiced(ref))<6:
                log("Звуковой пример пропущен (нужно 0.5–12 с непустого звука): "+example.name);continue
            for at,score in match_frames(frames,ref,threshold,stop):
                if at<media.duration:
                    out.append({"time":at,"label":example.stem[:80],"confidence":score})
        except (core.MediaError,OSError) as e:log("Звуковой пример пропущен: "+example.name+" • "+str(e))
    progress(1,"Сопоставление звуков завершено")
    return out
