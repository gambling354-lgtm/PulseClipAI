"""Local diagnostics; no network calls, installs or uploads."""
import importlib.util, platform, shutil
from . import core
def inspect(stop=None,progress=lambda p,s:None):
    lines=[f"Система: {platform.system()} {platform.release()}",f"Python: {platform.python_version()}"]
    for i,name in enumerate(("ffmpeg","ffprobe","ffplay","tesseract")):
        progress(i*.12,"Проверка "+name)
        try:
            path=core.binary(name)
            lines.append(f"{name}: найден ({path})")
        except core.MediaError as e: lines.append(str(e))
    try:
        progress(.55,"Проверка реального запуска NVENC")
        core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=0.15","-an","-c:v","h264_nvenc","-f","null","-"),stop)
        lines.append("NVENC: тестовое кодирование прошло")
    except core.MediaError as e: lines.append("NVENC: недоступен; CPU fallback активен\n"+str(e)[-500:])
    try:
        progress(.75,"Проверка фильтра субтитров")
        filters=core.run([core.binary("ffmpeg"),"-hide_banner","-filters"],stop).decode("utf-8","replace")
        lines.append("ASS-субтитры: "+("доступны" if any(len(x.split())>1 and x.split()[1]=="ass" for x in filters.splitlines()) else "фильтр не найден"))
        lines.append("scale_cuda: "+("фильтр найден (поддержка GPU проверяется при анализе)" if any(len(x.split())>1 and x.split()[1]=="scale_cuda" for x in filters.splitlines()) else "фильтр не найден; CPU"))
        available={x.split()[1] for x in filters.splitlines() if len(x.split())>1}
        requirements={"highpass","acompressor","alimiter","amix","volume","asplit","sidechaincompress"}
        missing=requirements-available
        lines.append("Микрофон и приглушение: "+("фильтры доступны" if not missing else "нет фильтров "+", ".join(sorted(missing))))

    except core.MediaError as e: lines.append(str(e))
    lines.append("faster-whisper: "+("установлен (модель/CUDA здесь не запускаются)" if importlib.util.find_spec("faster_whisper") else "не установлен"))
    progress(1,"Диагностика завершена")
    return "\n".join(lines)

def render_benchmark(stop=None,progress=lambda p,s:None):
    """Short real local end-to-end render; no user recording or network needed."""
    import tempfile,time
    from pathlib import Path
    lines=["Тест локального экспорта 1080×1920, 60 FPS","Синтетический источник 1920×1080, 60 FPS, 3 секунды; профили на реальном матче могут дать другое время."]
    smi=shutil.which("nvidia-smi")
    if smi:
        try:
            gpu=core.run([smi,"--query-gpu=name,driver_version,memory.total,memory.free","--format=csv,noheader,nounits"],stop,timeout=10).decode("utf-8","replace").strip()
            if gpu:lines.append("NVIDIA (модель, драйвер, всего/свободно МБ): "+gpu)
        except core.MediaError:lines.append("nvidia-smi: данные недоступны")
    else:lines.append("nvidia-smi не найден; реальная проба кодировщика всё равно выполняется.")
    with tempfile.TemporaryDirectory(prefix="pulseclip_benchmark_") as d:
        root=Path(d);src=root/"synthetic.mkv"
        progress(.02,"Создание тестового источника")
        t=time.perf_counter()
        core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=1920x1080:rate=60:duration=3","-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=3","-map","0:v","-map","1:a","-c:v","libx264","-preset","ultrafast","-threads","4","-c:a","aac",src),stop,timeout=90)
        lines.append(f"Создание источника: {time.perf_counter()-t:.2f} с (не входит в время экспорта)")
        m=core.probe(src,stop)
        for i,(label,nvenc) in enumerate((("Запрошен NVENC",True),("CPU",False))):
            dest=root/f"render_{i}.mp4";t=time.perf_counter();logs=[]
            try:
                encoder=core.export(m,0,3,dest,"fit",0,nvenc,stop,lambda p,s:progress(.10+.43*(i+p),label+" • "+s),logs.append,quality="balanced",fps=60,resolution="1080")
                elapsed=max(.001,time.perf_counter()-t);v=core.probe(dest,stop)
                lines.append(f"{label}: фактически {encoder}, {elapsed:.2f} с, {3/elapsed:.2f}× длительности, {v.width}×{v.height} {v.fps:.0f} FPS, {dest.stat().st_size/1048576:.2f} МиБ")
                if nvenc and encoder!="h264_nvenc":lines.append("  NVENC не использован; время включает попытку и резервный CPU.")
            except core.MediaError as e:lines.append(f"{label}: ошибка: {str(e).replace(str(root),'[тест]').strip()[-500:]}")
        progress(1,"Тест экспорта завершён")
    lines.append("Результаты измерены здесь на искусственном видео; не гарантия скорости матча, не стресс-тест и не тест Whisper/CUDA.")
    return "\n".join(lines)

def hardware_status(stop=None):
    """Actual short encoder/decoder capability probe. No claimed GPU from name alone."""
    import os
    from pathlib import Path
    result={"gpu":"","nvenc":False,"nvdec":False,"nvdec_filter":False,"ocr":False,"ffmpeg":False,"speech":False,"details":[]}
    smi=shutil.which("nvidia-smi")
    if not smi and os.name=="nt":
        p=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"NVIDIA Corporation"/"NVSMI"/"nvidia-smi.exe"
        if p.is_file():smi=str(p)
        else:
            p=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32"/"nvidia-smi.exe"
            if p.is_file():smi=str(p)
    if smi:
        try:result["gpu"]=core.run([smi,"--query-gpu=name,driver_version,memory.total","--format=csv,noheader,nounits"],stop,timeout=8).decode("utf-8","replace").strip()
        except (OSError,core.MediaError) as e:result["details"].append("NVIDIA: "+str(e)[:250])
    try:
        core.binary("ffprobe");core.binary("ffplay")
        core.run([core.binary("ffmpeg"),"-version"],stop,timeout=8);result["ffmpeg"]=True
        core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=0.15","-an","-c:v","h264_nvenc","-f","null","-"),stop,timeout=12)
        result["nvenc"]=True
    except (OSError,core.MediaError) as e:result["details"].append("NVENC/FFmpeg: "+str(e)[-350:])
    if result["ffmpeg"]:
        try:
            filters=core.run([core.binary("ffmpeg"),"-hide_banner","-filters"],stop,timeout=8).decode("utf-8","replace")
            result["nvdec_filter"]="scale_cuda" in filters
        except (OSError,core.MediaError):pass
    if result["ffmpeg"] and (result["gpu"] or result["nvenc"]):
        import tempfile
        try:
            with tempfile.TemporaryDirectory(prefix="pulseclip_gpu_") as folder:
                sample=Path(folder)/"test.mkv"
                core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=1","-c:v","libx264","-preset","ultrafast","-threads","2",sample),stop,timeout=20)
                core.run(core.ffmpeg("-hwaccel","cuda","-hwaccel_output_format","cuda","-i",sample,"-an","-vf","fps=1,hwdownload,format=nv12","-f","null","-"),stop,timeout=20)
                result["nvdec"]=True
        except (OSError,core.MediaError) as e:result["details"].append("NVDEC: "+str(e)[-350:])
    try:result["ocr"]="eng" in core.run([core.binary("tesseract"),"--list-langs"],stop,timeout=8).decode("utf-8","replace").splitlines()
    except (OSError,core.MediaError) as e:result["details"].append("OCR: "+str(e)[:250])
    result["speech"]=importlib.util.find_spec("faster_whisper") is not None
    return result
