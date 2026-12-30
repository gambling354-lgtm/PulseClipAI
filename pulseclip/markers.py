"""Import explicit source-time markers (CSV/TSV). No game telemetry implied."""
import csv, math, re
from pathlib import Path
def parse_time(value):
    text=str(value).strip().replace(",",".")
    if ":" not in text: seconds=float(text)
    else:
        vals=text.split(":")
        if len(vals) not in (2,3) or any(not v for v in vals): raise ValueError("Формат времени: секунды, MM:SS или HH:MM:SS")
        if any(float(v)<0 for v in vals): raise ValueError("Отрицательное время")
        seconds=0
        for v in vals:seconds=seconds*60+float(v)
    if not math.isfinite(seconds) or seconds<0:raise ValueError("Некорректное время")
    return seconds
def load(path,duration):
    if Path(path).stat().st_size>2_000_000:raise ValueError("Слишком большой файл меток")
    text=Path(path).read_text(encoding="utf-8-sig")
    if len(text)>2_000_000:raise ValueError("Слишком большой файл меток")
    first=next((x for x in text.splitlines() if x.strip()),"")
    delimiter="\t" if "\t" in first else ";" if ";" in first else ","
    result=[]
    for i,row in enumerate(csv.reader(text.splitlines(),delimiter=delimiter),1):
        if not row or not row[0].strip():continue
        if row[0].strip().lower() in {"time","timestamp","время","seconds"}:continue
        try: at=parse_time(row[0])
        except ValueError as e:raise ValueError(f"Строка {i}: {e}") from e
        if at>=duration:raise ValueError(f"Строка {i}: метка вне записи")
        label=" ".join(row[1:]).strip()[:160] or "Ручная метка"
        result.append({"time":at,"label":label})
    if len(result)>1000:raise ValueError("Допустимо не более 1000 меток")
    return sorted(result,key=lambda x:x["time"])

def chapter_markers(chapters,duration):
    """Treat embedded chapter starts as explicit hints only when requested."""
    if not isinstance(chapters,list):raise ValueError("Некорректный список глав")
    result=[];seen=set()
    for ch in chapters:
        try:
            t=float(ch["start_time"])
            if not math.isfinite(t) or not 0<=t<duration:continue
            title=" ".join(str(ch.get("tags",{}).get("title","")).split())[:145] or "Без названия"
            key=(round(t,3),title)
            if key in seen:continue
            seen.add(key);result.append({"time":t,"label":"Глава: "+title,"source":"chapter","weight":1.0})
        except (KeyError,ValueError,TypeError,AttributeError):continue
        if len(result)>1000:raise ValueError("В записи больше 1000 глав")
    return sorted(result,key=lambda x:x["time"])

def embedded(media,stop=None):
    """Read chapter metadata with FFprobe; never changes the recording."""
    import json
    from . import core
    raw=core.run([core.binary("ffprobe"),"-v","error","-show_chapters","-of","json",media.path],stop,timeout=30)
    data=json.loads(raw)
    if not isinstance(data,dict):raise ValueError("Не удалось прочитать главы записи")
    return chapter_markers(data.get("chapters",[]),media.duration)
