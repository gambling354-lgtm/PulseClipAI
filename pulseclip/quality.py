"""Non-destructive independent check of exported media, with full decoding."""
from __future__ import annotations
import json, math, os, tempfile, time
from pathlib import Path
from . import core,loudness
W,H=32,18
SAMPLE_FPS=2

def inspect(path,stop=None,progress=lambda p,s:None,*,measure_loudness=False):
    path=Path(path).resolve()
    result={"file":path.name,"status":"error","errors":[],"warnings":[],"media":{},"metrics":{}}
    def error(s):result["errors"].append(s)
    def warn(s):result["warnings"].append(s)
    try:
        core.check_cancel(stop)
        before=path.stat();progress(.03,"Чтение параметров MP4")
        m=core.probe(path,stop)
        result["media"]={"duration":round(m.duration,3),"size_bytes":before.st_size,"width":m.width,"height":m.height,"fps":m.fps,"video_codec":m.video_codec,"audio_codecs":[a["codec"] for a in m.audio]}
        if path.suffix.casefold()!=".mp4":error("Ожидался файл MP4")
        if (m.width,m.height) not in ((1080,1920),(720,1280)):error("Не соответствует вертикальному формату PulseClip")
        if m.video_codec!="h264":error("Видеокодек не H.264")
        if min(abs(m.fps-x) for x in (30,60))>.05:error("FPS отличается от 30/60")
        if len(m.audio)>1:error("Ожидалась одна итоговая аудиодорожка")
        if not m.audio:warn("Нет аудиодорожки")
        elif any(a["codec"]!="aac" for a in m.audio):error("Аудиокодек не AAC")
        # Video is fully decoded, even though only two low-resolution samples per second
        # are retained. The audio streams are also decoded to a null sink in this pass.
        args=core.ffmpeg("-xerror","-i",path)
        if m.audio:args+=["-map","0:a","-vn","-f","null",os.devnull]
        args+=["-map","0:v:0","-an","-vf",f"fps={SAMPLE_FPS},scale={W}:{H},format=gray","-f","rawvideo","pipe:1"]
        frames=black=frozen=0;prev=None
        for frame in core.pipe_blocks(args,W*H,stop):
            if len(frame)!=W*H:raise core.MediaError("Неполный кадр при декодировании результата")
            frames+=1
            if sum(v<24 for v in frame)>=W*H*.98:black+=1
            if prev is not None and sum(abs(a-b) for a,b in zip(prev,frame))/(W*H)<.5:frozen+=1
            prev=frame
            if frames%max(1,SAMPLE_FPS*2)==0:progress(.05+.72*min(1,frames/(m.duration*SAMPLE_FPS)),"Полное декодирование")
        if not frames:raise core.MediaError("Нет читаемых кадров")
        result["metrics"].update(decoded=True,sampled_frames=frames,black_ratio=round(black/frames,4),static_ratio=round(frozen/max(1,frames-1),4))
        if abs(frames/SAMPLE_FPS-m.duration)>max(1.,m.duration*.03):warn("Длительность видеоряда заметно отличается от длительности контейнера")
        if black/frames>.75:warn("Большая часть проверенных кадров почти чёрная")
        if frames>=6 and frozen/(frames-1)>.95:warn("Почти нет изменений изображения на проверенных кадрах")
        if len(m.audio)==1:
            levels=core.audio_levels(m,0,stop,lambda p:progress(.78+.18*p,"Проверка уровня звука"))
            if not levels:warn("Нет читаемых отсчётов звука")
            else:
                # AAC encoder padding can produce a tiny extra quiet block.
                levels=levels[:max(1,math.ceil(m.duration-.05))]
                quiet=sum(v<-50 for v in levels)/len(levels)
                result["metrics"].update(quiet_audio_ratio=round(quiet,4),max_audio_level_db=round(max(levels),2))
                if quiet>.95:warn("Почти весь проверенный звук тише -50 dBFS")
                if len(levels)<m.duration-1.5:warn("Аудиодорожка заметно короче контейнера")
        if measure_loudness and len(m.audio)==1:
            progress(.96,"Измерение LUFS и истинных пиков")
            try:
                met=loudness.measure(path,0,m.duration,stop=stop);result["metrics"].update(met)
                if met["true_peak_dbtp"] is not None and met["true_peak_dbtp"]>=0:warn("Истинный пик достигает или превышает 0 dBTP")
            except (ValueError,core.MediaError,OSError) as exc:warn("Измерение LUFS недоступно: "+str(exc)[:150])
        after=path.stat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):error("Файл изменился в ходе проверки")
    except (OSError,ValueError,core.MediaError) as e:
        detail=str(e)
        for form in {str(path),path.as_posix(),str(path).replace(chr(92),chr(92)*2)}:detail=detail.replace(form,path.name)
        error(detail[:1000] or type(e).__name__)
    result["status"]="error" if result["errors"] else "warning" if result["warnings"] else "ok"
    progress(1,"Проверка завершена")
    return result

def batch(paths,stop=None,progress=lambda p,s:None,*,measure_loudness=False):
    paths=list(dict.fromkeys(str(Path(p).resolve()) for p in paths))
    if not paths or len(paths)>500:raise ValueError("Выберите от 1 до 500 роликов")
    rows=[]
    for i,p in enumerate(paths):
        core.check_cancel(stop)
        rows.append(inspect(p,stop,lambda x,s:progress((i+x)/len(paths),f"{i+1}/{len(paths)} • {s}"),measure_loudness=measure_loudness))
    counts={k:sum(r["status"]==k for r in rows) for k in ("ok","warning","error")}
    return {"schema":1,"created":time.strftime("%Y-%m-%dT%H:%M:%S%z"),"summary":counts,"files":rows}

def format_report(report):
    q=report["summary"]
    lines=[f"Готово: {q['ok']} без замечаний, {q['warning']} с предупреждениями, {q['error']} с ошибками.",""]
    for row in report["files"]:
        m=row["media"];state={"ok":"OK","warning":"ВНИМАНИЕ","error":"ОШИБКА"}[row["status"]]
        lines.append(f"[{state}] {row['file']}")
        if m:lines.append(f"  {m['width']}×{m['height']} | {m['fps']:.2f} FPS | {m['duration']:.2f} с | {m['size_bytes']/1048576:.1f} МБ")
        met=row["metrics"]
        if "integrated_lufs" in met:
            lines.append(f"  LUFS: {met['integrated_lufs']} | dBTP: {met['true_peak_dbtp']} | LRA: {met['range_lu']}")
        lines.extend("  • "+x for x in row["errors"]+row["warnings"])
    lines.extend(["","Сигналы тишины, чёрного/статичного изображения — предупреждения, а не гарантия качества монтажа. Проверка не оценивает сюжет или правила конкретной площадки."])
    return "\n".join(lines)

def save_report(report,path):
    path=Path(path).resolve();path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():raise ValueError("Отчёт уже существует")
    tmp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,delete=False) as f:
            tmp=Path(f.name);json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
        if path.exists():raise ValueError("Отчёт уже существует")
        tmp.rename(path);return path
    finally:
        if tmp:tmp.unlink(missing_ok=True)
