"""Isolated subprocess for the lightweight editor. JSON-lines over private pipes."""
from __future__ import annotations
import base64, json, os, sys, threading, time, traceback
from dataclasses import asdict
from pathlib import Path
from . import core, storage, playerkills, trackroles, opendota, diagnostics, studio_prefs, studio_selection, source_tracks, catalog, voice_reactions, studio_pro, studio_waveform, health_hud, framing, editing, clipedit, reactions, update_bundle, compilation, __version__
from .cache import FeatureCache, fingerprint

def local_history():
    rows=[]
    with storage.db() as con:
        for path,body in con.execute("SELECT path,clips FROM jobs ORDER BY updated DESC LIMIT 100"):
            try:rows.append((path,[core.Clip(**c) for c in json.loads(body)]))
            except (ValueError,TypeError):continue
    return rows

def local_profile():return studio_pro.profile(local_history())

KDA_ROI_KEY=["player-kda-v10-confirmed-auto-roi"]

def _cached_roi(cache):
    if cache is None:return None
    try:return list(playerkills.validate_roi(cache.get(KDA_ROI_KEY)))
    except (ValueError,TypeError):return None

def _save_kda(cache,roi,step,events,stats):
    if cache is None:return
    key=["player-kda-v10",list(roi),step]
    if cache.put(key,{"events":[asdict(e) for e in events],"stats":stats}):
        playerkills.discard_checkpoints(cache,roi,step)

def execute(job,stop,progress,log):
    from . import studio_batch, mix_preview, gsi

    kind=job["kind"]
    if kind=="batch_rows":return studio_batch.rows()
    if kind=="batch":return studio_batch.run(job["paths"],job.get("prefs",{}),stop,progress,log,execute)
    if kind=="ping":return {"pong":True}
    if kind=="preferences":return studio_prefs.load()
    if kind=="diagnostics":return diagnostics.hardware_status(stop)
    if kind=="update_find":
        return update_bundle.discover(job["folder"],__version__)
    if kind=="update_remote_check":
        return update_bundle.remote_check(job["feed"],__version__)
    if kind=="update_remote_stage":
        return update_bundle.remote_stage(job["feed"],__version__,storage.ROOT/"updates",stop,progress)
    if kind=="update_stage":
        return update_bundle.stage(job["archive"],__version__,storage.ROOT/"updates",stop,progress)
    if kind=="compilation_collect":
        items,missing=compilation.collect(job["paths"])
        return {"items":[asdict(x) for x in items],"missing":[Path(x).name for x in missing]}
    if kind in ("compilation_plan","compilation_render"):
        items=[compilation.Item(**{**x,"identity":tuple(x["identity"]),"clip":core.Clip(**x["clip"])}) for x in job["items"]]
        if kind=="compilation_plan":return compilation.plan(items,float(job["budget"]),job.get("order","hook"))
        cfg=studio_prefs.validate(job.get("prefs",{}))
        return compilation.render(items,job["dest"],game_gain=cfg["game_gain"]/100,mic_gain=cfg["mic_gain"]/100,audio_profile=cfg["audio_profile"],fade=cfg["fade"],layout=job.get("layout","fit"),nvenc=job.get("nvenc",True),stop=stop,progress=progress,log=log,
            subtitles=job.get("subtitles",False),caption_style=cfg["caption_style"],caption_position=cfg["caption_position"],caption_words=cfg["caption_words"],srt=cfg["srt"],quality=job.get("quality","balanced"),fps=60,resolution="1080")
    if kind=="personal_profile":
        return local_profile()
    if kind=="history":
        return [{"path":r[0],"updated":r[4]} for r in storage.history()[:200]]
    if kind=="match":
        if "file" in job:
            p=Path(job["file"])
            if p.stat().st_size>80*1024*1024:raise ValueError("JSON больше 80 МБ")
            data=json.loads(p.read_text(encoding="utf-8-sig"))
        else:data=opendota.fetch_match(job["match_id"],stop=stop)
        players=data.get("players",[])
        if not isinstance(players,list) or not players:raise ValueError("JSON не содержит игроков")
        return {"players":[{"name":str(p.get("personaname") or p.get("name") or f"Игрок {i+1}"),"hero":p.get("hero_id"),"account":p.get("account_id"),"kills":p.get("kills"),"kills_log":p.get("kills_log")} for i,p in enumerate(players)]}
    if kind=="load":
        m=core.probe(job["path"],stop)
        return {"media":asdict(m),"identity":fingerprint(m.path),"clips":[asdict(c) for c in storage.stored(m.path) or []],"roles":source_tracks.get(m.path,len(m.audio)) or trackroles.suggest(m.audio)}
    m=core.Media(**job["media"])
    identity=job["identity"]
    def unchanged():
        if fingerprint(m.path)!=identity:raise core.MediaError("Запись изменилась. Откройте завершённый файл заново.")
    unchanged()
    if kind=="mix_preview":
        cfg=studio_prefs.validate(job.get("prefs",{}));a,b=job["start"],job["end"]
        path=mix_preview.render(m,a,b,job.get("game"),job.get("mic"),cfg,storage.ROOT/"audio_proxies",stop,progress)
        unchanged();return {"path":path,"start":a,"end":b}
    if kind=="waveform":
        tracks=list(dict.fromkeys(t for t in (job.get("game"),job.get("mic")) if t is not None))
        cache=FeatureCache(storage.ROOT/"cache",m.path)
        result={}
        for i,t in enumerate(tracks):
            result[str(t)]=studio_waveform.scan(m,t,stop,lambda p:progress((i+p)/len(tracks),"Форма звука • дорожка "+str(t+1)),cache)
        unchanged()
        return {"hz":studio_waveform.HZ,"tracks":result}
    if kind=="caption_generate":
        c=core.Clip(**job["clip"]);core.validate_clip(m,c.start,c.end)
        track=job["track"]
        if not isinstance(track,int) or not 0<=track<len(m.audio):raise ValueError("Выберите аудиодорожку")
        if c.end-c.start>600:raise ValueError("Распознавание за раз: не более 10 минут")
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            wav=Path(d)/"clip.wav"
            progress(.03,"Вырезаем звук выбранного клипа")
            core.run(core.ffmpeg("-y","-ss",c.start,"-i",m.path,"-t",c.end-c.start,"-map",f"0:a:{track}","-vn","-ac","1","-af","aresample=16000:async=1:first_pts=0","-ar",16000,wav),stop)
            sample=core.Media(str(wav),c.end-c.start,1,1,[{"index":0,"title":"speech","codec":"pcm_s16le"}])
            rows=core.speech_segments(sample,0,job["model"],job["device"],stop,lambda p:progress(.08+.92*p,"Распознавание речи клипа • Whisper"),log)
            for row in rows:
                row["start"]+=c.start;row["end"]+=c.start
                for w in row.get("words",[]):w["start"]+=c.start;w["end"]+=c.start
            unchanged()
            return clipedit.slice_segments(rows,c.start,c.end)
    if kind=="cover":
        import tempfile
        c=core.Clip(**job["clip"]);core.validate_clip(m,c.start,c.end)
        dest=Path(job["dest"])
        if dest.suffix.lower()!=".png" or dest.exists():raise ValueError("Выберите новый файл PNG")
        at=max(c.start,min(c.end-.05,float(job["time"])))
        layout,pos=framing.resolve(c,job.get("layout","fit"))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);graph=core.filter_video(layout,30,position=pos,zoom=framing.clip_zoom(c))
            title=editing.clean_title(job.get("title",""))
            if title and editing.write_ass(root/"captions.ass",[],0,3,title=title):
                graph=graph.replace("[v]","[base]")+";[base]ass=captions.ass[v]"
            progress(.25,"Создаём обложку 1080×1920")
            args=core.ffmpeg("-ss",at,"-i",m.path,"-filter_complex_threads","2","-filter_complex",graph,"-map","[v]","-frames:v","1","-c:v","png","-f","image2pipe","pipe:1")
            # ffmpeg path resolved by core; escape path by using relative to process cwd in run.
            body=core.run(args,stop,timeout=60,cwd=root)
            import struct
            if body[:8]!=b"\x89PNG\r\n\x1a\n" or struct.unpack(">II",body[16:24])!=(1080,1920):raise core.MediaError("Неверный размер обложки")
            unchanged();core.check_cancel(stop)
            with tempfile.NamedTemporaryFile(dir=dest.parent,suffix=".png",delete=False) as f:tmp=Path(f.name);f.write(body)
            try:
                if dest.exists():raise ValueError("Файл уже существует")
                tmp.replace(dest)
            finally:tmp.unlink(missing_ok=True)
        return {"path":str(dest)}
    if kind=="vertical_preview":
        c=core.Clip(**job["clip"]);core.validate_clip(m,c.start,c.end)
        layout,pos=framing.resolve(c,job.get("layout","fit"))
        data=core.preview_png(m,float(job["time"]),stop,layout=layout,max_width=360,max_height=640,position=pos,zoom=framing.clip_zoom(c))
        return base64.b64encode(data).decode("ascii")
    if kind=="preview":
        size=(1024,576) if job.get("calibration") else (max(240,min(1600,int(job.get("width",560)))),max(128,min(900,int(job.get("height",315)))))
        data=core.preview_png(m,float(job["time"]),stop,max_width=size[0],max_height=size[1])
        return base64.b64encode(data).decode("ascii")
    if kind=="kda_check":
        roi=job.get("roi")
        if roi is None:roi=playerkills.discover(m,stop,lambda p,s:progress(p*.5,s),at=job.get("time"))
        if roi is None:return {"ok":False,"samples":[],"readable":0,"gpu":False,"roi":None,"note":"K/D/A не найден. Выберите на кадре только три числа в строке У/С/П."}
        check=playerkills.preflight(m,roi,stop,lambda p,s:progress(.5+.5*p,s),at=job.get("time"),quick=bool(job.get("quick",False)))
        return {**check,"roi":roi}
    if kind=="diagnostic_clip":
        # Local-only short native-resolution video, no audio/mic or metadata.
        dest=Path(job["dest"])
        if dest.suffix.lower()!=".mkv":raise ValueError("Используйте формат MKV")
        if dest.resolve()==Path(m.path).resolve():raise ValueError("Нельзя перезаписывать исходник")
        center=max(0.,min(float(job["time"]),m.duration))
        start=max(0.,min(center-15.,max(0.,m.duration-30.)))
        length=min(30.,m.duration-start)
        import tempfile
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=dest.parent,suffix=".mkv",delete=False) as f:tmp=Path(f.name)
            progress(.20,"Сохраняем 30 секунд исходника без звука")
            try:
                core.run(core.ffmpeg("-y","-ss",start,"-i",m.path,"-t",length,"-map","0:v:0","-c:v","copy","-an","-sn","-dn","-map_metadata","-1","-avoid_negative_ts","make_zero",tmp),stop,timeout=90)
                info=core.probe(tmp,stop)
                if info.duration>45 or tmp.stat().st_size>480*1024**2:raise core.MediaError("Нужна точная нарезка или уменьшение размера")
            except core.MediaError:
                progress(.35,"Кодируем точный диагностический отрывок без звука")
                core.run(core.ffmpeg("-y","-ss",start,"-i",m.path,"-t",length,"-map","0:v:0","-c:v","libx264","-preset","veryfast","-crf","17","-maxrate","40M","-bufsize","80M","-threads","4","-an","-sn","-dn","-map_metadata","-1",tmp),stop,timeout=180)
                info=core.probe(tmp,stop)
            unchanged();core.check_cancel(stop)
            if info.audio or info.width!=m.width or info.height!=m.height:raise ValueError("Проверка диагностического файла не прошла")
            tmp.replace(dest);progress(1,"Диагностический отрывок сохранён")
            return {"path":str(dest),"start":start,"duration":info.duration,"size":dest.stat().st_size}
        finally:
            if tmp:tmp.unlink(missing_ok=True)
    if kind=="save":
        storage.remember(m.path,[core.Clip(**c) for c in job["clips"]],identity[1:3])
        return True
    if kind=="analyze":
        mode=job["mode"];roi=job.get("roi");events=[];stats={};trace={};source="";fallback=""
        prefs=studio_prefs.validate(job.get("prefs",{}))
        if prefs["game_profile"]=="generic" and mode not in ("reactions","heuristic"):mode="heuristic"
        before,after,merge_gap,step=prefs["before"],prefs["after"],prefs["merge_gap"],prefs["step"]
        context_limit=max(100,before+after)
        gpu=bool(job.get("gpu_decode",False))
        want_supplement=mode in ("hybrid","smart")
        from . import preference_model
        history=local_history() if prefs["personalize"] and mode not in ("ocr","match","gsi") else []
        learned=studio_pro.profile(history);model=preference_model.train(history)
        def personalize(rows):return preference_model.apply(studio_pro.personalize(rows,learned),model)
        if model:log(f"Локальная модель ранжирования: {model['samples']} оценок")
        if learned:log("Персонализация кандидатов: "+str(learned))
        ocr_end=.39 if mode=="smart" else .52 if mode in ("auto","hybrid","voice_hybrid") else .98
        profile_used=False
        if "game" in job and "mic" in job:
            try:source_tracks.save(m,{"game":job["game"],"mic":job["mic"],"audio":job["game"] if job["game"] is not None else job["mic"]},identity)
            except (OSError,ValueError) as e:log("Выбор дорожек не сохранён: "+str(e))
        cache=FeatureCache(storage.ROOT/"cache",m.path) if job.get("cache",True) else None
        fresh_kda=bool(job.get("fresh_kda")) and mode in ("auto","ocr","hybrid","voice_hybrid","smart","match")
        if fresh_kda and cache:
            cache.delete(KDA_ROI_KEY);log("K/D/A: запрошен новый OCR без промежуточного кэша")
        def cached_kda(region):
            if cache is None:return None
            key=["player-kda-v10",list(region),step]
            if fresh_kda:
                cache.delete(key);playerkills.discard_checkpoints(cache,region,step)
                return None
            return cache.get(key)
        # Prefer an exact, complete telemetry journal for normal kill modes.
        # Partial journals remain explicit opt-in; never combine unaligned duplicate kills.
        journal=gsi.load(storage.ROOT,identity,m.duration) if mode in ("auto","ocr","hybrid","voice_hybrid","smart","gsi") else None
        used_gsi=bool(journal and (journal["complete"] or mode=="gsi") and not fresh_kda)
        exact_source="Dota GSI + OBS" if used_gsi else "K/D/A"
        if mode=="gsi" and not used_gsi:
            raise ValueError("Для этой записи нет синхронизированного журнала GSI. Используйте K/D/A или запишите следующий матч с подключением GSI/OBS.")
        if used_gsi:
            events=journal["events"];source=exact_source;fallback=journal["reason"]
            log(f"GSI: {len(events)} событий • {fallback}");progress(ocr_end if mode!="gsi" else .98,"Локальный журнал Dota GSI / OBS")
        elif mode=="match":
            offset=job.get("offset")
            if offset is None:
                progress(.02,"Автосинхронизация журнала по личным убийствам")
                if roi is None:roi=_cached_roi(cache)
                if roi is None and job.get("profile_roi"):
                    if playerkills.validate_profile(m,job["profile_roi"],stop):roi=job["profile_roi"]
                if roi is None:roi=playerkills.discover(m,stop,lambda p,s:progress(p*.1,s),at=job.get("check_time"))
                if roi is None:raise ValueError("Для автосинхронизации нужен читаемый K/D/A. Выделите область или укажите смещение вручную.")
                saved=cached_kda(roi)
                if isinstance(saved,dict) and "events" in saved and "stats" in saved:
                    found=[playerkills.Kill(**e) for e in saved["events"]];stats=saved["stats"];log("K/D/A: данные из кэша")
                else:
                    check=playerkills.preflight(m,roi,stop,lambda p,s:progress(.1+.08*p,s),at=job.get("check_time"),gpu=gpu)
                    log(check["note"])
                    if not check["ok"]:raise ValueError(check["note"]+" Укажите смещение матча вручную.")
                    if cache and job.get("roi") is None:cache.put(KDA_ROI_KEY,list(roi))
                    found,stats=playerkills.scan(m,roi,stop,lambda p,s:progress(.18+.72*p,s),step=step,gpu=check["gpu"],log=log,checkpoint=cache)
                    _save_kda(cache,roi,step,found,stats)
                sync=playerkills.align_offset(playerkills.raw_match_times(job["match"],job["player"]),found)
                if sync is None:raise ValueError("Не удалось однозначно синхронизировать минимум три убийства. Укажите смещение 0:00 матча вручную.")
                offset=sync["offset"];fallback=f"Автосмещение {offset:.1f} с, совпало {sync['matched']}/{sync['observed']} событий, погрешность до {sync['max_residual']:.1f} с. Проверьте паузы и границы.";log(fallback)
            events=playerkills.match_kills(job["match"],job["player"],float(offset),m.duration)
            source="Журнал матча"
        elif mode in ("auto","ocr","hybrid","voice_hybrid","smart"):
            source="OCR K/D/A";legacy_kda=None
            try:
                if roi is None:
                    roi=_cached_roi(cache)
                    if roi is not None:log("K/D/A: область этой записи из промежуточного кэша")
                if roi is None and job.get("profile_roi"):
                    progress(.02,"Проверка сохранённой области K/D/A")
                    if playerkills.validate_profile(m,job["profile_roi"],stop):roi=job["profile_roi"];profile_used=True;log("Область K/D/A подтверждена по сохранённому профилю")
                if roi is None:
                    roi=playerkills.discover(m,stop,lambda p,s:progress(p*.09,s),at=job.get("check_time"))
                if roi is None:raise core.MediaError("Строка K/D/A не найдена однозначно. Выделите её на кадре вручную.")
                saved=cached_kda(roi)
                if want_supplement and isinstance(saved,dict) and "events" in saved and "stats" in saved and saved["stats"].get("participation_schema")!=2:
                    legacy_kda=saved;saved=None
                    log("Обновление старого OCR-кэша для обнаружения ассистов. Старые убийства сохранены на случай ошибки.")
                if isinstance(saved,dict) and "events" in saved and "stats" in saved:
                    events=[playerkills.Kill(**e) for e in saved["events"]];stats=saved["stats"];log("K/D/A: данные из кэша")
                else:
                    check=playerkills.preflight(m,roi,stop,lambda p,s:progress(.09+.08*p,s),at=job.get("check_time"),gpu=gpu)
                    log(check["note"])
                    if not check["ok"]:
                        if cache and job.get("roi") is None:cache.delete(KDA_ROI_KEY)
                        raise core.MediaError(check["note"])
                    if cache and job.get("roi") is None:cache.put(KDA_ROI_KEY,list(roi))
                    events,stats=playerkills.scan(m,roi,stop,lambda p,s:progress(.17+(ocr_end-.17)*p,s),step=step,gpu=check["gpu"],log=log,checkpoint=cache)
                    _save_kda(cache,roi,step,events,stats)
                log(f"K/D/A: прочитано {stats['readable']} из {stats['frames']} кадров, событий {len(events)}, сбросов {stats['resets']}")
                if stats.get("aux_glitches",0):log(f"K/D/A: отброшено аномальных скачков D/A: {stats['aux_glitches']}")
                if not events:fallback="OCR не обнаружил устойчивых увеличений счётчика K/D/A."
                readable=stats["readable"]/max(1,stats["frames"])
                if readable<.40:
                    # Long lobby / desktop portions must not erase a reliably
                    # localized transition inside a readable gameplay segment.
                    # Still require a confirmed baseline and sufficient samples.
                    if events and stats["readable"]>=12 and stats.get("initial_kda") is not None and stats["resets"]<=max(1,stats["readable"]//90):
                        fallback=f"Низкое покрытие K/D/A ({readable:.0%} записи). Локализованные события сохранены, возможны ошибки и пропуски; проверьте клипы."
                        stats["partial_coverage"]=True
                    else:
                        fallback="K/D/A читается ненадёжно. Выберите кадр матча и запустите автопоиск K/D/A либо выделите три числа.";events=[]
                        if job.get("roi") is None:
                            if cache:cache.delete(KDA_ROI_KEY)
                            roi=None
                elif readable<.75:fallback=f"Низкая читаемость HUD ({readable:.0%}); возможны пропуски. Проверьте выделенную область."
                if stats.get("unlocalized_kills",0):
                    msg=f"K/D/A: ещё {stats['unlocalized_kills']} возможных убийств между плохо читаемыми кадрами; точное время неизвестно, клипы не созданы."
                    fallback=(fallback+" • " if fallback else "")+msg;log(msg)
                    fallback+=" Откройте K/D/A → Интервалы на проверку."
                    for interval in stats.get("unlocalized",[])[:20]:
                        log(f"Неуточнённый интервал: {interval['start']:.1f}–{interval['end']:.1f} с, +{interval['count']} K")
            except (core.MediaError,OSError,ValueError) as e:
                fallback=str(e);log(fallback)
                if legacy_kda is not None:
                    events=[playerkills.Kill(**e) for e in legacy_kda["events"]];stats=legacy_kda["stats"]
                    fallback+=" • Прежние убийства восстановлены из кэша; ассисты недоступны."
                    log(fallback)
                elif job.get("roi") is None:roi=None
        from . import highlight_plan
        voices=[];guesses=[]
        clips=playerkills.build_clips(events,m.duration,before=before,after=after,merge_gap=merge_gap,max_span=context_limit)
        if mode in ("voice_hybrid","reactions","hybrid","smart"):
            try:
                voices=voice_reactions.analyze(m,job.get("game"),job.get("mic"),stop,
                    lambda p,s:progress((.40+.16*p if mode=="smart" else .53+.22*p if mode=="hybrid" else .53+.46*p if mode=="voice_hybrid" else .99*p),s),
                    log,cache,prefs,job.get("speech",False),job.get("device","cpu"))
                voices=personalize(voices)
                source=(exact_source+" + голосовые кандидаты" if events else "Голосовые кандидаты (не подтверждённые убийства)")
                if not voices:log("Выраженные голосовые реакции не обнаружены.")
            except (core.MediaError,OSError,ValueError) as e:
                log("Аудио: "+str(e));fallback=(fallback+" • " if fallback else "")+str(e)
        if mode=="heuristic" or want_supplement or (mode=="auto" and not clips and not used_gsi):
            if fallback:log("Переход к поиску активности: "+fallback)
            # Do not silently pretend audio/visual guesses are player kills.
            try:
                guesses=core.analyze(m,job.get("game"),job.get("mic"),count=20,length=60,
                    use_speech=job.get("speech",False),model=prefs["speech_model"],device=job.get("device","cpu"),stop=stop,
                    progress=lambda p,s:progress((.57+.23*p) if mode=="smart" else (.76+.23*p) if mode=="hybrid" else (.55+.44*p) if mode=="auto" else p*.99,s),log=log,profile="dota" if prefs["game_profile"]=="dota" else "balanced",adaptive=True,cache=cache,
                    min_score=30 if want_supplement else 20,trace=trace.update,detect_episodes=True,fast_audio=True,gpu_decode=gpu,
                    guard_crosstalk=True,guard_motion=True,smart_context=True,max_clip=max(120,context_limit),detect_killfeed=prefs["game_profile"]=="dota")
            except (core.MediaError,OSError,ValueError) as e:
                if not want_supplement:raise
                log("Дополнительный поиск активности не завершён: "+str(e))
                fallback=(fallback+" • " if fallback else "")+"Дополнительный поиск: "+str(e)
                guesses=[]
            for c in guesses:
                # Extend short guesses, not just fixed 19–20s fragments.
                anchor=c.anchor if c.anchor is not None else (c.start+c.end)/2
                if c.end-c.start<before+after:
                    c.start=max(0,min(c.start,anchor-before));c.end=min(m.duration,max(c.end,anchor+after))
                c.category="Кандидат • "+("тимфайт" if c.score_details.get("combat_points",0)>=5 and c.score_details.get("combat_focus_coverage",0)>=.65 and c.score_details.get("combat_contrast",0)>=.065 else c.category)
            personalize(guesses)
            if want_supplement:
                # The global ranker can discard a combat candidate because its
                # padded window overlaps a kill. Use raw episode evidence first.
                clips=highlight_plan.refine_kills(clips,trace.get("episodes",[]),m.duration,max(120,context_limit))
                source=exact_source+" + голосовые и игровые кандидаты" if events else "Кандидаты активности (личные убийства не распознаны)"
            else:clips=guesses;source="Активность движения/звука (не личные убийства)" if prefs["game_profile"]=="generic" else "Эвристика движения/звука/HUD (не личные убийства)"
        participation_count=0
        if want_supplement:
            from . import participation
            rows=journal.get("participation",[]) if used_gsi else stats.get("participation",[]) if stats.get("readable",0)/max(1,stats.get("frames",0))>=.40 and stats.get("readable",0)>=12 and stats.get("resets",0)==0 else []
            if used_gsi and not journal.get("participation_available",False):
                fallback=(fallback+" • " if fallback else "")+"Журнал GSI старого формата: ассисты не сохранены. Для этой записи используйте новый OCR."
            if not used_gsi and "participation" not in stats and stats.get("frames"):
                log("Старый кэш K/D/A: участие недоступно. Новый OCR необходим для поиска ассистов.")
                fallback=(fallback+" • " if fallback else "")+"Для поиска ассистов запустите новый OCR K/D/A без кэша."
            if rows:
                clips,participation_count=participation.plan(clips,rows,trace.get("episodes",[]),m.duration,prefs["extra_limit"],max(120,context_limit),personalize)
                log(f"Участие в драке: {len(rows)} изменений D/A, {participation_count} самостоятельных кандидатов")
                if participation_count and not events:source="Участие по K/D/A + игровые/голосовые кандидаты"
        if mode in ("voice_hybrid","reactions","hybrid","smart"):
            voices,removed=highlight_plan.filter_mic_copies(voices,trace,m.duration)
            if removed:log(f"Звук игры в микрофоне: отброшено {removed} дублированных акустических кандидатов (тихий остаточный сигнал)")
            clips=highlight_plan.voice(clips,voices,m.duration,prefs["reaction_limit"],max(120,context_limit))
        if want_supplement:
            raw_episodes=highlight_plan.episode_candidates(trace.get("episodes",[]),m.duration,max(120,context_limit))
            clips=highlight_plan.supplements(clips,guesses+personalize(raw_episodes),m.duration,max(0,prefs["extra_limit"]-participation_count))
        if mode=="smart":
            try:
                if used_gsi and journal.get("hp_coverage",0)>=.8:
                    hp=gsi.health_clips(journal,m.duration);progress(.99,"Кандидаты низкого HP из GSI");log(f"GSI HP: {len(hp)} кандидатов; без сканирования HUD")
                else:hp=health_hud.scan(m,stop,lambda p:progress(.81+.18*p,"Экспериментальный анализ полосы HP"),log,cache)
                for c in sorted(personalize(hp),key=lambda c:-c.score)[:prefs["extra_limit"]]:
                    covered=next((x for x in clips if x.start<=c.score_details["low_at"] and x.end>=c.score_details["recovered_at"]),None)
                    if covered:
                        covered.reasons.append("В этом клипе также возможное восстановление низкого HP"+(" по GSI" if c.score_details.get("gsi_hp") else ""))
                        covered.score_details["has_hp_candidate"]=True
                        covered.score_details.setdefault("hp_evidence_spans",[]).append([c.score_details["low_at"],c.score_details["recovered_at"]])
                    else:clips.append(c)
                clips.sort(key=lambda c:(c.start,c.end))
                source=(exact_source+" + расширенные кандидаты" if events else "Участие по K/D/A + расширенные кандидаты" if participation_count else "Расширенные кандидаты, убийства не подтверждены")
            except (core.MediaError,OSError,ValueError) as e:
                log("HP: "+str(e))
        if stats.get("partial_coverage"):
            for c in clips:
                if c.score_details.get("player_kills"):
                    c.score_details["partial_kda_coverage"]=True
                    c.reasons.append("K/D/A читался лишь на части записи: возможны ошибки и пропуски")
        studio_pro.tag_multikills(clips)
        unchanged();core.check_cancel(stop)
        if not clips and mode in ("ocr","match") and not fallback:fallback="В выбранном диапазоне нет обнаруженных убийств."
        # Preserve previous saved edits if requested; do not silently replace them with a failed scan.
        review_stats={"restored":0,"preserved":0}
        if clips:
            from . import reconcile
            clips,review_stats=reconcile.restore(clips,storage.stored(m.path) or [],m.duration)
            if review_stats["restored"] or review_stats["preserved"]:
                log(f"История: перенесено оценок/правок {review_stats['restored']}, сохранено отдельно {review_stats['preserved']}")
            storage.remember(m.path,clips,identity[1:3])
            if trace:storage.remember_trace(m.path,{k:v for k,v in trace.items() if k!="speech"})
        return {"clips":[asdict(c) for c in clips],"source":source,"roi":roi,"stats":stats,"note":fallback,"profile_used":profile_used,"review_stats":review_stats}
    if kind in ("export","montage"):
        cfg=studio_prefs.validate(job.get("prefs",{}))
        options=dict(game_gain=cfg["game_gain"]/100,mic_gain=cfg["mic_gain"]/100,audio_profile=cfg["audio_profile"],fade=cfg["fade"],subtitles=job.get("subtitles",False),caption_style=cfg["caption_style"],caption_position=cfg["caption_position"],caption_words=cfg["caption_words"],srt=cfg["srt"],quality=job.get("quality","balanced"),fps=60,resolution="1080")

        clips=[core.Clip(**c) for c in job["clips"]]
        folder=Path(job["dest"]).parent if kind=="montage" else Path(job["folder"]); folder.mkdir(parents=True,exist_ok=True)
        if not clips:raise ValueError("Нет фрагментов")
        g,mic=job.get("game"),job.get("mic")
        tracks=list(dict.fromkeys(i for i in (g,mic) if i is not None))
        try:source_tracks.save(m,{"game":g,"mic":mic,"audio":tracks[0] if tracks else None},identity)
        except (OSError,ValueError) as e:log("Выбор дорожек не сохранён: "+str(e))
        if kind=="montage":
            dest=Path(job["dest"])
            result=core.export_montage(m,clips,dest,job.get("layout","fit"),tracks[0] if tracks else None,job.get("nvenc",True),stop,progress,log,mix_tracks=tracks if len(tracks)>1 else None,mic_track=mic,force_audio=True,**options)
            unchanged();return {"path":result}
        results=[]
        for i,c in enumerate(clips):
            core.check_cancel(stop);unchanged()
            stem=f"{Path(m.path).stem[:70]}_{int(c.start):05d}_{int(c.end):05d}"
            dest=folder/(stem+".mp4");j=1
            while dest.exists():dest=folder/(f"{stem}_{j}.mp4");j+=1
            layout,pos=framing.resolve(c,job.get("layout","fit"))
            enc=core.export(m,c.start,c.end,dest,layout,
                tracks[0] if tracks else None,job.get("nvenc",True),stop,
                lambda p,s:progress((i+p)/len(clips),f"{i+1}/{len(clips)} • {s}"),log,
                mix_tracks=tracks if len(tracks)>1 else None,mic_track=mic,segments=c.segments,title=c.title,position=pos,tracking=framing.tracking_target(c),zoom=framing.clip_zoom(c),**options)
            results.append({"path":str(dest),"encoder":enc});log(f"Сохранено: {dest.name} ({enc})")
            try:catalog.register(dest,m.path,"clip",enc,c,log)
            except (OSError,ValueError) as e:log("Каталог: "+str(e))
        return results
    raise ValueError("Неизвестная операция")

def main():
    # Separate process has no Tk imports. Cancellation propagates to FFmpeg/Tesseract.
    stop=threading.Event()
    lock=threading.Lock()
    def emit(kind,data):
        with lock:
            print(json.dumps({"kind":kind,"data":data},ensure_ascii=True,allow_nan=False),flush=True)
    job=json.loads(sys.stdin.readline())
    def cancel_reader():
        for line in sys.stdin:
            if line.strip()=="cancel":stop.set()
        stop.set()
    threading.Thread(target=cancel_reader,daemon=True).start()
    last=[0.0]
    def progress(p,s):
        now=time.monotonic()
        if now-last[0]>=.1 or p>=1:
            last[0]=now;emit("progress",[p,s])
    try:emit("done",execute(job,stop,progress,lambda s:emit("log",str(s))))
    except core.Cancelled:emit("cancel",None)
    except Exception as e:emit("log",traceback.format_exc());emit("error",str(e))

if __name__=="__main__":main()
