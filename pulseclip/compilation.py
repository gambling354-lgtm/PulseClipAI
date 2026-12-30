"""Non-destructive cross-recording compilation from analyzed original files."""
from __future__ import annotations
from dataclasses import dataclass,replace
import math, tempfile, uuid, json
from pathlib import Path
from . import core,storage,review,trackroles,framing,editing,source_tracks
from .cache import fingerprint

@dataclass(frozen=True)
class Item:
    source:str
    identity:tuple
    clip:core.Clip
    game:int|None=None
    mic:int|None=None
    audio:int|None=None
    explicit_roles:bool=False

def collect(paths,only_favorites=False,exclude_rejected=True,only_approved=False):
    """Snapshot history clips and source identities, without reading full recordings."""
    items=[];missing=[]
    for p in dict.fromkeys(str(Path(p).resolve()) for p in paths):
        try:
            before=tuple(fingerprint(p));clips=storage.stored(p)
            if clips is None or tuple(fingerprint(p))!=before:raise ValueError("Исходник изменился")
        except (OSError,ValueError):missing.append(p);continue
        saved=source_tracks.get(p,identity=before)
        for c in storage.eligible(clips,only_favorites,exclude_rejected):
            if only_approved and c.rating!=1:continue
            items.append(Item(p,before,c, saved["game"],saved["mic"],saved["audio"],True) if saved is not None else Item(p,before,c))
    if len(items)>100:raise ValueError("Выберите меньше записей: максимум 100 подходящих клипов")
    return items,missing

def plan(items,budget=60,order="hook"):
    """Use exact per-source non-overlap selection on disjoint virtual timelines.
    A clip from another match is never treated as overlapping the first match.
    """
    sources={}
    for item in items:
        c=item.clip
        if not math.isfinite(c.start) or not math.isfinite(c.end) or not 0<=c.start<c.end:raise ValueError("Некорректный клип")
        sources[item.source]=max(sources.get(item.source,0.),c.end)
    offsets={};offset=0.
    for source,last in sources.items():
        offsets[source]=offset;offset+=math.ceil(last)+1
    virtual=[replace(x.clip,start=x.clip.start+offsets[x.source],end=x.clip.end+offsets[x.source]) for x in items]
    result=review.montage_plan(virtual,budget,order)
    result["duration"]=sum(items[i].clip.end-items[i].clip.start for i in result["selected"])
    return result

def validate(items,budget=0):
    if not 1<=len(items)<=100:raise ValueError("Выберите 1–100 фрагментов")
    if not math.isfinite(budget) or not 0<=budget<=3600:raise ValueError("Некорректный бюджет")
    duration=0.;grouped={}
    for item in items:
        c=item.clip
        if not math.isfinite(c.start) or not math.isfinite(c.end) or not 0<=c.start<c.end:raise ValueError("Некорректные границы")
        duration+=c.end-c.start
        grouped.setdefault(item.source,[]).append((c.start,c.end))
    if budget and duration>budget+1e-8:raise ValueError("Превышен бюджет монтажа")
    for bounds in grouped.values():
        bounds.sort()
        if any(b>c+1e-8 for (_,b),(c,_) in zip(bounds,bounds[1:])):raise ValueError("Фрагменты одной записи пересекаются")
    return duration

def verify(item):
    try:
        if tuple(fingerprint(item.source))==item.identity:return
    except OSError:pass
    raise core.MediaError("Исходник изменился или недоступен: "+Path(item.source).name)

def render(items,dest,layout="fit",nvenc=True,stop=None,progress=lambda p,s:None,log=lambda s:None,
           *,mix=True,auto_title=False,budget=0,**options):
    """Render from originals once, normalize stereo AAC including silent inputs.
    Mixed NVENC/CPU parts are never concatenated: rebuild all prior GPU parts on CPU.
    """
    items=list(items);validate(items,budget)
    dest=Path(dest).resolve()
    if dest.suffix.lower()!=".mp4" or dest.exists() or any(dest==Path(x.source).resolve() for x in items):raise ValueError("Выберите новый MP4")
    dest.parent.mkdir(parents=True,exist_ok=True);core.ensure_free_space(dest.parent)
    media={}
    for x in items:
        core.check_cancel(stop);verify(x)
        if x.source not in media:media[x.source]=core.probe(x.source,stop)
        core.validate_clip(media[x.source],x.clip.start,x.clip.end)
    tmp=dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.tmp.mp4")
    opts=dict(options);srt=opts.pop("srt",False);word_mode=opts.get("caption_words",True)
    opts.pop("mix_tracks",None);opts.pop("mic_track",None);opts.pop("force_audio",None)
    strict=opts.get("verify_decode",False)
    try:
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".pulseclip_compilation_") as folder:
            root=Path(folder);gpu=[];last_encoder=""
            def part(i,hardware):
                item=items[i];c=item.clip;m=media[item.source];verify(item)
                roles=trackroles.suggest(m.audio)
                g=item.game if item.explicit_roles or item.game is not None else roles["game"]
                mic=item.mic if item.explicit_roles or item.mic is not None else roles["mic"]
                mix_tracks=(g,mic) if mix and g is not None and mic is not None and g!=mic else None
                if any(t is not None and not 0<=t<len(m.audio) for t in (g,mic)):raise ValueError("Дорожка не существует")
                track=item.audio if item.explicit_roles else g if g is not None else roles["audio"]
                if track is not None and not 0<=track<len(m.audio):raise ValueError("Дорожка экспорта не существует")
                if roles["inferred"] and not item.explicit_roles:log("Проверяйте роли дорожек: "+Path(m.path).name)
                effective,pan=framing.resolve(c,layout)
                return core.export(m,c.start,c.end,root/f"part_{i:03}.mp4",effective,track,hardware,stop,
                    lambda p,s:progress((i+p)*.93/len(items),f"Сборка {i+1}/{len(items)} • {s}"),log,
                    segments=c.segments,title=editing.suggested_title(c) if auto_title else c.title,position=pan,tracking=framing.tracking_target(c),zoom=framing.clip_zoom(c),
                    mix_tracks=mix_tracks,mic_track=mic,force_audio=True,**opts)
            for i in range(len(items)):
                core.check_cancel(stop)
                last_encoder=part(i,nvenc)
                if last_encoder=="libx264":
                    nvenc=False
                    if gpu:
                        log("NVENC отказал: предыдущие части перекодируются на CPU")
                        for j in gpu:
                            (root/f"part_{j:03}.mp4").unlink();part(j,False)
                        gpu.clear()
                else:gpu.append(i)
            offset=0.;captions=[];parts=[]
            for i,item in enumerate(items):
                core.check_cancel(stop);p=root/f"part_{i:03}.mp4";m=core.probe(p,stop)
                if len(m.audio)!=1 or m.audio[0]["codec"]!="aac":raise core.MediaError("Часть без нормализованного AAC")
                c=item.clip
                for seg in editing.captions(c.segments,c.start,c.end,word_mode):
                    captions.append({"start":offset+seg["start"],"end":offset+seg["end"],"text":seg["text"]})
                parts.append({"source":Path(item.source).name,"start":c.start,"end":c.end,"score":c.score,"output_start":round(offset,3),"output_end":round(offset+m.duration,3)})
                offset+=m.duration
            manifest=root/"list.txt";manifest.write_text("".join(f"file 'part_{i:03}.mp4'\n" for i in range(len(items))),encoding="ascii")
            progress(.95,"Склейка записей")
            core.run(core.ffmpeg("-y","-f","concat","-safe","1","-i",manifest,"-c","copy","-movflags","+faststart",tmp),stop)
            m=core.probe(tmp,stop);expected=(720,1280) if str(opts.get("resolution","1080"))=="720" else (1080,1920)
            if ((m.width,m.height)!=expected or m.video_codec!="h264" or abs(m.fps-opts.get("fps",60))>.05
                or len(m.audio)!=1 or m.audio[0]["codec"]!="aac" or abs(m.duration-offset)>max(.6,len(items)*.06)):
                raise core.MediaError("Сборка не прошла проверку выходного формата")
            if strict:progress(.98,"Полное декодирование");core.verify_render(tmp,m.duration,stop)
            for x in items:verify(x)
            core.check_cancel(stop)
            if dest.exists():raise core.MediaError("Файл назначения появился во время сборки")
            tmp.rename(dest)
            if srt and captions and not dest.with_suffix(".srt").exists():
                try:editing.write_srt(dest.with_suffix(".srt"),captions,0,offset,False)
                except OSError as e:log("SRT не сохранён: "+str(e))
            progress(1,"Сборка завершена")
            return {"path":str(dest),"encoder":last_encoder,"parts":parts,"duration":m.duration}
    finally:tmp.unlink(missing_ok=True)

def write_manifest(result,dest):
    """Shareable order/timing report, basenames only, no transcripts."""
    import os
    target=Path(dest);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():raise ValueError("Отчёт уже существует")
    tmp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=target.parent,delete=False) as f:
            tmp=Path(f.name);json.dump({"schema":1,"kind":"compilation","output":Path(result["path"]).name,"encoder":result["encoder"],"duration":result["duration"],"parts":result["parts"]},f,ensure_ascii=False,indent=2,allow_nan=False)
        if target.exists():raise ValueError("Отчёт уже существует")
        tmp.rename(target)
    finally:
        if tmp:tmp.unlink(missing_ok=True)
