"""One FFmpeg demux pass for aligned game and microphone signal features."""
from __future__ import annotations
import array, math, sys
from . import features, episodes, crosstalk
RATE=8000

def scan(media,tracks,mic_track=None,stop=None,progress=lambda x:None,guard=False):
    from . import core
    tracks=list(dict.fromkeys(tracks))
    if not tracks or len(tracks)>2 or any(type(t) is not int or not 0<=t<len(media.audio) for t in tracks):raise ValueError("Некорректные дорожки совместного анализа")
    if mic_track is not None and mic_track not in tracks:raise ValueError("Микрофон не входит в набор")
    core.check_cancel(stop)
    # Pad each stream independently to the video timeline, then interleave.
    # No audio mix: left and right channels retain independent signals.
    graph=";".join(f"[0:a:{t}]aformat=channel_layouts=mono,aresample={RATE}:async=1:first_pts=0,apad=whole_dur={media.duration:.6f}[a{i}]" for i,t in enumerate(tracks))
    if len(tracks)==2:graph+=";[a0][a1]join=inputs=2:channel_layout=stereo:map=0.0-FL|1.0-FR[out]"
    else:graph+=";[a0]anull[out]"
    width=len(tracks);levels={t:[] for t in tracks};envelope=[]
    stream=crosstalk.Stream(RATE) if guard and width==2 and mic_track is not None and crosstalk.available() else None
    cleaned=[];clean_env=[];copy=[]
    def accept(result):
        if result is None:return
        samples,corr,delay=result
        cleaned.append(features.audio_db(samples))
        step=RATE//episodes.ACOUSTIC_RATE
        clean_env.extend(features.audio_db(samples[a:a+step]) for a in range(0,len(samples),step))
        copy.append(round(corr,4) if corr>=crosstalk.MIN_CORR else 0.)

    args=core.ffmpeg("-i",media.path,"-filter_complex_threads","2","-filter_complex",graph,"-map","[out]","-t",str(media.duration),"-ar",RATE,"-ac",width,"-f","s16le","pipe:1")
    for raw in core.pipe_blocks(args,RATE*width*2,stop):
        data=array.array("h");data.frombytes(raw[:len(raw)//(width*2)*(width*2)])
        if sys.byteorder!="little":data.byteswap()
        for i,t in enumerate(tracks):
            samples=data[i::width]
            if not samples:continue
            levels[t].append(features.audio_db(samples))
            if t==mic_track:
                step=RATE//episodes.ACOUSTIC_RATE
                envelope.extend(features.audio_db(samples[a:a+step]) for a in range(0,len(samples),step))
        if stream:
            gi=next(i for i,t in enumerate(tracks) if t!=mic_track);mi=tracks.index(mic_track)
            accept(stream.push(data[gi::width],data[mi::width]))
        done=len(levels[tracks[0]])
        if done%10==0:progress(min(1,done/media.duration))
    if stream:accept(stream.finish())
    expected=math.ceil(media.duration)
    if any(not v or abs(len(v)-expected)>1 for v in levels.values()):raise core.MediaError("Неполный совместный анализ аудио")
    if mic_track is not None and abs(len(envelope)-math.ceil(media.duration*episodes.ACOUSTIC_RATE))>1:raise core.MediaError("Неполный анализ микрофона")
    progress(1)
    return (levels,envelope,{"levels":cleaned,"envelope":clean_env,"copy":copy} if stream else None) if guard else (levels,envelope)

def cached_scan(media,tracks,mic_track,cache,stop=None,progress=lambda x:None,log=lambda s:None,guard=False):
    from . import core
    tracks=list(dict.fromkeys(tracks))
    keys={t:["audio",t,"timeline-v3-padded"] for t in tracks}
    ekey=["mic-envelope",mic_track,episodes.ACOUSTIC_RATE,"timeline-v3-padded"]
    def read(key,n):
        x=cache.get(key) if cache else None
        return x if isinstance(x,list) and abs(len(x)-n)<=1 and bool(x) and all(type(v) in (float,int) and math.isfinite(v) for v in x) else None
    data={t:read(k,math.ceil(media.duration)) for t,k in keys.items()}
    envelope=read(ekey,math.ceil(media.duration*episodes.ACOUSTIC_RATE)) if mic_track is not None else []
    gkey=["waveform-copy-v1",tracks,mic_track]
    active=guard and len(tracks)==2 and mic_track is not None and crosstalk.available()
    corrected=cache.get(gkey) if active and cache else None
    def valid_guard(x):
        return isinstance(x,dict) and all(isinstance(x.get(k),list) and abs(len(x[k])-n)<=1 and all(type(v) in (float,int) and math.isfinite(v) for v in x[k]) for k,n in (("levels",math.ceil(media.duration)),("copy",math.ceil(media.duration)),("envelope",math.ceil(media.duration*episodes.ACOUSTIC_RATE))))
    core.check_cancel(stop)
    if all(v is not None for v in data.values()) and envelope is not None and (not active or valid_guard(corrected)):
        log("Кэш: совместный анализ аудио");progress(1);return (data,envelope,corrected if active else None) if guard else (data,envelope)
    if active:data,envelope,corrected=scan(media,tracks,mic_track,stop,progress,guard=True)
    else:data,envelope=scan(media,tracks,mic_track,stop,progress);corrected=None
    if cache:
        for t,k in keys.items():cache.put(k,data[t])
        if mic_track is not None:cache.put(ekey,envelope)
        if active and valid_guard(corrected):cache.put(gkey,corrected)
    log("Аудио: совместный анализ за один проход")
    return (data,envelope,corrected) if guard else (data,envelope)
