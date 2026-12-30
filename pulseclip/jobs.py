"""Immutable queued export plan and crash-safe, verifiable per-file receipts."""
from __future__ import annotations
from dataclasses import asdict
import hashlib,json,uuid,tempfile,os
from pathlib import Path
from . import core,storage,framing,editing,reporting,catalog
from .cache import fingerprint
def source_signature(path):
    s=Path(path).stat();return [s.st_size,s.st_mtime_ns]
def create_plan(media,clips,out,layout,track,nvenc,options,report):
    if not clips:raise ValueError("Нет фрагментов для плана")
    return {"schema":1,"id":uuid.uuid4().hex[:16],"source":media.path,"signature":source_signature(media.path),"fingerprint":fingerprint(media.path),
            "clips":[asdict(c) for c in clips],"out":str(Path(out).resolve()),"layout":layout,"track":track,"nvenc":bool(nvenc),"options":dict(options),"report":bool(report)}
def verify_source(media,plan):
    if media.path!=plan["source"] or source_signature(media.path)!=plan["signature"] or fingerprint(media.path)!=plan.get("fingerprint"):
        raise core.MediaError("Исходник изменился после сохранения плана. Добавьте запись заново.")
def hash_file(path,stop=None):
    before=Path(path).stat();h=hashlib.sha256()
    with Path(path).open("rb") as f:
        while True:
            core.check_cancel(stop);b=f.read(1024*1024)
            if not b:break
            h.update(b)
    after=Path(path).stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise core.MediaError("Выходной файл изменился во время проверки")
    return after.st_size,h.hexdigest()
def expected_video(path,clip,plan,stop=None,decode=False):
    m=core.probe(path,stop);opt=plan["options"]
    expected=(720,1280) if str(opt.get("resolution","1080"))=="720" else (1080,1920)
    audio=1 if opt.get("mix_tracks") or plan["track"] is not None else 0
    if ((m.width,m.height)!=expected or abs(m.fps-opt.get("fps",60))>.05 or m.video_codec!="h264"
        or len(m.audio)!=audio or abs(m.duration-(clip.end-clip.start))>.6):
        raise core.MediaError("Готовый файл не соответствует плану: "+str(path))
    if decode:
        # Only needed for a file published just before a crash, without a receipt.
        core.run(core.ffmpeg("-xerror","-i",path,"-map","0:v:0","-map","0:a?","-f","null","-"),stop,timeout=max(120,(clip.end-clip.start)*8))
    return m
def ensure_srt(target,c,options,log):
    side=target.with_suffix(".srt")
    if not options.get("srt") or not c.segments or side.exists():return
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=side.parent,suffix=".tmp",delete=False) as f:temp=Path(f.name)
        editing.write_srt(temp,c.segments,c.start,c.end,options.get("caption_words",True))
        if not side.exists():temp.rename(side)
    except OSError as e:log("SRT не сохранён: "+str(e))
    finally:
        if temp:temp.unlink(missing_ok=True)
def run(media,plan,stop=None,progress=lambda p,s:None,log=lambda s:None):
    verify_source(media,plan)
    if plan.get("schema")!=1 or not isinstance(plan.get("id"),str) or not __import__("re").fullmatch("[0-9a-f]{16}",plan["id"]):raise core.MediaError("Некорректный план")
    clips=[core.Clip(**c) for c in plan["clips"]];opt=plan["options"];out=Path(plan["out"]);out.mkdir(parents=True,exist_ok=True)
    total=len(clips)
    if not 1<=total<=1000:raise core.MediaError("Некорректное количество клипов в плане")
    files=[];nvenc=plan["nvenc"]
    for i,c in enumerate(clips):
        core.check_cancel(stop);verify_source(media,plan)
        core.validate_clip(media,c.start,c.end)
        effective,pan=framing.resolve(c,plan["layout"])
        target=out/f"{Path(media.path).stem[:55]}_auto_{plan['id']}_{i+1:03d}.mp4"
        receipt=storage.receipt(media.path,plan["id"],i)
        if target.exists():
            if receipt and Path(receipt["target"])!=target:raise core.MediaError("Путь результата отличается от плана")
            progress(i/total,f"Проверка готового клипа {i+1}/{total}")
            expected_video(target,c,plan,stop,decode=receipt is None)
            size,digest=hash_file(target,stop)
            if receipt and (size!=receipt["size"] or digest!=receipt["sha256"]):
                raise core.MediaError("Готовый файл был изменён. Переместите его перед повтором: "+str(target))
            encoder=receipt["encoder"] if receipt else "recovered"
            log("Возобновление: файл проверен "+str(target))
        else:
            encoder=core.export(media,c.start,c.end,target,effective,plan["track"],nvenc,stop,lambda p,s:progress((i+p)/total,f"{i+1}/{total} • {s}"),log,segments=c.segments,title=c.title,position=pan,**opt)
            size,digest=hash_file(target,stop)
        if encoder=="libx264":nvenc=False
        verify_source(media,plan);core.check_cancel(stop)
        storage.record_output(media.path,plan["id"],i,target,size,digest,encoder)
        catalog.register(target,media.path,"queue",encoder,c,log)
        ensure_srt(target,c,opt,log);files.append(str(target))
    if plan["report"]:
        report=out/f"{Path(media.path).stem[:55]}_auto_{plan['id']}_report.json"
        if not report.exists():
            try:reporting.write_report(report,media.path,clips,files)
            except (OSError,ValueError) as e:log("Отчёт не сохранён: "+str(e))
    progress(1,"План экспорта завершён");return files
