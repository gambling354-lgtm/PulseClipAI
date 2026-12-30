"""Short, local OBS track check. Mono 16kHz estimates, not a speaker classifier."""
from __future__ import annotations
import array, math, sys
RATE=16000
def db(value):
    return round(max(-100,20*math.log10(max(1e-5,value/32768))),1)
def metrics(samples):
    if not samples:return {"rms":-100.,"peak":-100.,"quiet":1.}
    peak=max(abs(v) for v in samples);rms=math.sqrt(sum(v*v for v in samples)/len(samples))
    blocks=[samples[i:i+RATE//10] for i in range(0,len(samples),RATE//10)]
    quiet=sum(1 for b in blocks if db(math.sqrt(sum(v*v for v in b)/len(b)))<-50)/len(blocks)
    return {"rms":db(rms),"peak":db(peak),"quiet":round(quiet,3)}
def correlation(a,b):
    n=min(len(a),len(b))
    if n<160:return None
    a=a[:n];b=b[:n];ma=sum(a)/n;mb=sum(b)/n
    dot=sum((x-ma)*(y-mb) for x,y in zip(a,b))
    xx=sum((x-ma)**2 for x in a);yy=sum((y-mb)**2 for y in b)
    if xx<=0 or yy<=0:return None
    return round(max(-1,min(1,dot/math.sqrt(xx*yy))),3)
def inspect(media,at,game,mic,stop=None,progress=lambda p,s:None):
    from . import core
    length=min(10.,media.duration);start=max(0,min(at-length*.5,media.duration-length))
    selected=list(dict.fromkeys(t for t in (game,mic) if t is not None))
    result={"start":start,"end":start+length,"tracks":{},"correlation":None,"same_track":game is not None and game==mic}
    if not selected:return result
    arrays={}
    for i,track in enumerate(selected):
        if not isinstance(track,int) or not 0<=track<len(media.audio):raise ValueError("Нет выбранной аудиодорожки")
        core.check_cancel(stop);progress(i/len(selected),"Проверка дорожки "+str(track+1))
        raw=core.run(core.ffmpeg("-ss",str(start),"-i",media.path,"-t",str(length),"-map",f"0:a:{track}","-vn","-ac","1","-af",f"aresample={RATE}:async=1:first_pts=0","-ar",RATE,"-f","s16le","pipe:1"),stop,timeout=45)
        a=array.array("h");a.frombytes(raw)
        if sys.byteorder!="little":a.byteswap()
        arrays[track]=a
        result["tracks"][track]=metrics(a)
    if game is not None and mic is not None and game!=mic:result["correlation"]=correlation(arrays[game],arrays[mic])
    progress(1,"Проверка дорожек завершена")
    return result
def format_report(report,media,game,mic):
    rows=[f"Интервал: {report['start']:.1f}–{report['end']:.1f} с (оценка по моно 16 кГц)."]
    for role,track in (("Игра",game),("Микрофон",mic)):
        if track is None:rows.append(f"{role}: дорожка не выбрана");continue
        row=report["tracks"].get(track)
        if row is None:continue
        rows.append(f"{role}: №{track+1} {media.audio[track].get('title','')} — RMS {row['rms']:.1f} dBFS, пик {row['peak']:.1f} dBFS, тихих блоков {row['quiet']:.0%}.")
        if row["quiet"]>.95:rows.append("  Почти тишина на этом интервале. Проверьте другой момент записи.")
    if report["same_track"]:rows.append("Выбрана одна и та же дорожка игры и микрофона; независимый микс недоступен.")
    corr=report["correlation"]
    if corr is not None:
        rows.append(f"Сходство формы сигналов (корреляция): {corr:.3f}.")
        if abs(corr)>.95:rows.append("Возможны дублирующиеся дорожки. Проверьте настройки OBS.")
    rows.append("Это диагностические признаки, а не определение голоса или гарантия отсутствия перегрузки.")
    return "\n".join(rows)
