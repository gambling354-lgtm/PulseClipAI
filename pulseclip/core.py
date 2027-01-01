from __future__ import annotations
import array, json, math, os, re, shutil, subprocess, sys, threading, time
from dataclasses import dataclass, asdict, field
from . import ranking, editing, focus, features, soundmatch, reactions, events as game_events, framing, selection, episodes, audioscan, clipcontext, loudness, motionguard, markers as marker_io, killfeed
from pathlib import Path
from statistics import median
from typing import Callable

VIDEO_EXT = {".mkv", ".mp4", ".mov", ".webm", ".avi"}
class Cancelled(Exception): pass
class MediaError(Exception): pass
def check_cancel(stop):
    if stop and stop.is_set(): raise Cancelled("Операция отменена")
def binary(name):
    # Installer writes local, absolute tool paths beside the actual executable.
    # No shell expansion, no network lookup; fall back if an installed tool moves.
    if name in ("ffmpeg","ffprobe","ffplay","tesseract"):
        for folder in (Path(sys.executable).parent,Path(__file__).resolve().parents[1]):
            try:
                value=json.loads((folder/"runtime_paths.json").read_text(encoding="utf-8-sig")).get(name)
                candidate=Path(value) if isinstance(value,str) else None
                if candidate and candidate.is_absolute() and candidate.is_file():return str(candidate)
            except (OSError,ValueError,TypeError,AttributeError):pass
    for base in (Path(__file__).resolve().parents[1], Path(sys.executable).parent, Path(os.environ.get("LOCALAPPDATA","."))/"Microsoft"/"WinGet"/"Links"):
        for folder in (base / "bin", base):
            for suffix in (".exe", ""):
                p = folder / (name + suffix)
                if p.is_file(): return str(p)
    if name=="tesseract" and os.name=="nt":
        candidate=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Tesseract-OCR"/"tesseract.exe"
        if candidate.is_file(): return str(candidate)
    found = shutil.which(name)
    if found: return found
    raise MediaError(f"Не найден {name}. Запустите setup.bat или добавьте программу в PATH.")
_spawn_lock=threading.RLock()
def spawn(args, **kw):
    args=[str(a) for a in args]
    if os.name == "nt":
        kw.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        kw.setdefault("stdin",subprocess.DEVNULL)
        # Packaged Windows processes inherit PyInstaller's DLL directory.
        # External FFmpeg/Tesseract/NVIDIA processes must use their own DLLs.
        frozen=getattr(sys,"frozen",False)
        internal=Path(args[0]).resolve().parent==Path(sys.executable).resolve().parent if frozen else False
        if frozen and not internal:
            import ctypes
            with _spawn_lock:
                try:
                    ctypes.windll.kernel32.SetDllDirectoryW(None)
                    return subprocess.Popen(args,**kw)
                finally:ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))
    return subprocess.Popen(args,**kw)
def run(args, stop=None, timeout=None, *, capture_stderr=False,cwd=None,on_poll=None):
    check_cancel(stop)
    p = spawn(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,cwd=cwd)
    deadline=time.monotonic()+timeout if timeout else None
    try:
        while True:
            try: out, err = p.communicate(timeout=.2); break
            except subprocess.TimeoutExpired:
                check_cancel(stop)
                if deadline and time.monotonic()>deadline:raise MediaError("Истекло время ожидания внешней программы")
                if on_poll is not None:on_poll()
        if p.returncode: raise MediaError(err.decode("utf-8","replace")[-3500:])
        return (out,err) if capture_stderr else out
    finally:
        if p.poll() is None: p.kill(); p.communicate()
@dataclass
class Media:
    path: str
    duration: float
    width: int
    height: int
    audio: list
    fps: float = 0.0
    video_codec: str = ""
@dataclass
class Clip:
    start: float
    end: float
    score: int
    reasons: list[str]
    transcript: str = ""
    category: str = "Активность"
    segments: list[dict] = field(default_factory=list)
    favorite: bool = False
    rating: int = 0
    anchor: float | None = None
    signals: list[float] = field(default_factory=list)
    captions_edited: bool = False
    bounds_edited: bool = False
    manual: bool = False
    title: str = ""
    title_edited: bool = False
    framing: dict = field(default_factory=dict)
    framing_edited: bool = False
    score_details: dict = field(default_factory=dict)
def probe(path, stop=None):
    data = json.loads(run([binary("ffprobe"), "-v","error","-show_streams","-show_format","-of","json",str(path)], stop,timeout=30))
    v = next((s for s in data["streams"] if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    if not v: raise MediaError("Нет видеодорожки")
    try: duration = float(data["format"].get("duration") or v["duration"])
    except (ValueError, KeyError, TypeError): raise MediaError("Не удалось определить длительность")
    if not math.isfinite(duration) or duration<=0: raise MediaError("Некорректная длительность")
    tracks = [s for s in data["streams"] if s["codec_type"]=="audio"]
    from fractions import Fraction
    try:fps=float(Fraction(v.get("r_frame_rate","0/1")))
    except (ValueError,TypeError,ZeroDivisionError):fps=0.0
    return Media(str(Path(path).resolve()),duration,int(v["width"]),int(v["height"]),
                 [{"index":i,"title":s.get("tags",{}).get("title",f"Дорожка {i+1}"),"codec":s.get("codec_name","")} for i,s in enumerate(tracks)],fps,v.get("codec_name",""))
def ffmpeg(*args):
    return [binary("ffmpeg"),"-hide_banner","-loglevel","error","-nostdin",*map(str,args)]
def pipe_blocks(args, block, stop=None, inactivity=120):
    # Read in a worker so cancellation does not depend on FFmpeg yielding data.
    import queue
    q=queue.Queue(maxsize=8); quit_read=threading.Event()
    p=spawn(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def put(item):
        while not quit_read.is_set():
            try: q.put(item,timeout=.1); return
            except queue.Full: pass
    def read():
        try:
            while not quit_read.is_set():
                b=p.stdout.read(block)
                if not b: break
                put(b)
        finally: put(None)
    t=threading.Thread(target=read,daemon=True); t.start()
    try:
        last=time.monotonic()
        while True:
            check_cancel(stop)
            try: b=q.get(timeout=.1);last=time.monotonic()
            except queue.Empty:
                if time.monotonic()-last>inactivity:raise MediaError("Декодирование не выдаёт данные")
                continue
            if b is None: break
            yield b
        deadline=time.monotonic()+inactivity
        while p.poll() is None:
            check_cancel(stop)
            if time.monotonic()>deadline:raise MediaError("FFmpeg не завершил декодирование")
            time.sleep(.05)
        if p.returncode!=0: raise MediaError("Ошибка декодирования FFmpeg")
    finally:
        quit_read.set()
        if p.poll() is None: p.kill()
        p.wait(); t.join(timeout=2); p.stdout.close()
def audio_levels(media, track, stop=None, progress=lambda x:None):
    levels=[]
    for b in pipe_blocks(ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-ac","1","-af","aresample=8000:async=1:first_pts=0","-ar","8000","-f","s16le","pipe:1"),16000,stop):
        a=array.array("h"); a.frombytes(b[:len(b)//2*2])
        if sys.byteorder!="little": a.byteswap()
        levels.append(features.audio_db(a))
        if len(levels)%10==0: progress(min(1,len(levels)/media.duration))
    return levels
def mic_envelope(media,track,stop=None,progress=lambda x:None):
    levels=[]
    # Preserve the audio stream's offset relative to the recording timeline.
    for b in pipe_blocks(ffmpeg("-i",media.path,"-map",f"0:a:{track}","-vn","-ac","1","-af","aresample=8000:async=1:first_pts=0","-ar","8000","-f","s16le","pipe:1"),2000,stop):
        a=array.array("h");a.frombytes(b[:len(b)//2*2])
        if sys.byteorder!="little":a.byteswap()
        if a:levels.append(features.audio_db(a))
        if len(levels)%80==0:progress(min(1,len(levels)/(media.duration*episodes.ACOUSTIC_RATE)))
    return levels

def motion_levels(media, stop=None, progress=lambda x:None, gpu=False, log=lambda s:None, *, guard=False):
    def decode(hardware):
        prev=None; levels=[]; pair=[]
        args=ffmpeg(*(["-hwaccel","cuda","-hwaccel_output_format","cuda"] if hardware else []),"-i",media.path,"-an","-map","0:v:0","-vf",
            "fps=2,scale_cuda=64:36:format=nv12,hwdownload,format=nv12,format=gray" if hardware else "fps=2,scale=64:36,format=gray","-f","rawvideo","pipe:1")
        for frame in pipe_blocks(args,2304,stop):
            if len(frame)!=2304:break
            pair.append(motionguard.measure(prev,frame) if guard else features.frame_change(prev,frame));prev=frame
            if len(pair)==2:
                levels.append(motionguard.aggregate(pair) if guard else .65*max(pair)+.35*sum(pair)/2);pair=[]
                if len(levels)%10==0:progress(min(1,len(levels)/media.duration))
        if pair:levels.append(motionguard.aggregate(pair) if guard else pair[0])
        return levels
    if gpu:
        try:
            levels=decode(True)
            if levels or media.duration<1:
                log("NVDEC / scale_cuda: анализ движения выполнен");return levels
        except MediaError as e:log("NVDEC недоступен, анализ CPU: "+str(e))
    return decode(False)
def killfeed_levels(media, stop=None, progress=lambda x:None):
    """Low-resolution 1 fps changes in Dota's upper-right HUD/kill-feed area."""
    vf="fps=1,crop=trunc(iw*0.42/2)*2:trunc(ih*0.34/2)*2:trunc(iw*0.58/2)*2:0,scale=64:36,format=gray"
    levels=[];previous=None
    for frame in pipe_blocks(ffmpeg("-i",media.path,"-an","-map","0:v:0","-vf",vf,"-f","rawvideo","pipe:1"),2304,stop):
        if len(frame)!=2304:continue
        levels.append(features.frame_change(previous,frame));previous=frame
        if len(levels)%30==0:progress(min(1,len(levels)/max(1,media.duration)))
    return levels

def normalize(values, floor=0):
    if not values: return []
    ordered=sorted(values)
    baseline=median(values); high=ordered[int((len(values)-1)*.95)]
    spread=max(floor,high-baseline,1)
    return [min(1,max(0,(v-baseline)/spread)) for v in values]
class EventDetector:
    """Optional detectors return evidence, not confirmed semantic understanding."""
    def detect(self, media, candidates, stop, progress): return {}
class DotaOCR(EventDetector):
    PATTERNS = [(p,label) for p,label,_,_ in game_events.RULES]
    def __init__(self,cache=None,region="full"):
        self.cache=cache;self.region=region;self.observations=[];self.samples=[];self.seen={}
    def detect(self, media, candidates, stop, progress, offsets=(-2,0,2)):
        exe=binary("tesseract"); result={}
        languages=run([exe,"--list-langs"],stop).decode("utf-8","replace").splitlines()
        lang="eng+rus" if "rus" in languages else "eng"
        # Deduplicate seeks even without a persistent cache. Do not retain frame images.
        seen=self.seen
        for i,t in enumerate(candidates):
            check_cancel(stop)
            for offset in offsets:
                at=round(max(0,min(max(0,media.duration-.1),t+offset)),2)
                if at in seen:labels=seen[at]
                else:
                    key=["ocr_v2",at,lang,self.region]
                    labels=self.cache.get(key) if self.cache else None
                    if not isinstance(labels,list):
                        if self.region=="banner":vf="crop=iw*0.84:ih*0.60:iw*0.08:0,scale=1280:-2"
                        elif self.region=="killfeed":vf="crop=iw*0.42:ih*0.34:iw*0.58:0,scale=1600:-2,eq=contrast=1.35:brightness=0.03"
                        else:vf="scale=1280:-2"
                        img=run(ffmpeg("-ss",str(at),"-i",media.path,"-frames:v","1","-vf",vf,"-c:v","pgm","-f","image2pipe","pipe:1"),stop,timeout=30)
                        raw=self.ocr(exe,img,stop,lang)
                        labels=game_events.classify(raw)
                        if self.cache:self.cache.put(key,labels)
                    seen[at]=labels
                    self.samples.append({"time":at,"labels":labels})
                    if labels:self.observations.append({"time":at,"labels":labels})
                if labels: result[t]=list(dict.fromkeys(result.get(t,[])+labels))
            progress((i+1)/max(1,len(candidates)))
        return result
    @staticmethod
    def ocr(exe,img,stop,lang="eng"):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"frame.pgm"; p.write_bytes(img)
            return run([exe,str(p),"stdout","-l",lang,"--psm","11"],stop,timeout=30).decode("utf-8","replace")
def speech_segments(media, track, model_name, device, stop, progress, log, language="auto"):
    # Isolated subprocess: cancel also interrupts model load and inference.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        wav=Path(d)/"speech.wav"; result=Path(d)/"segments.json"; status=Path(d)/"status.json"
        # Stream progress during decoding without keeping a full PCM copy in RAM.
        progress(.01)
        run(ffmpeg("-y","-i",media.path,"-map",f"0:a:{track}","-vn","-ac","1","-af","aresample=16000:async=1:first_pts=0","-ar","16000",str(wav)),stop)
        for dev in ([device,"cpu"] if device=="cuda" else [device]):
            result.unlink(missing_ok=True);status.unlink(missing_ok=True)
            from .studio_process import worker_command
            cmd=worker_command("speech")+[str(wav),str(result),model_name,dev,str(status),language]
            try:
                progress(.10)
                with tempfile.TemporaryFile() as err:
                    p=spawn(cmd,stdout=subprocess.DEVNULL,stderr=err)
                    try:
                        while p.poll() is None:
                            check_cancel(stop)
                            try:
                                info=json.loads(status.read_text(encoding="utf-8"))
                                at=float(info.get("at",0));duration=float(info.get("duration") or media.duration)
                                if math.isfinite(at) and math.isfinite(duration) and duration>0:progress(.1+.88*min(1,max(0,at/duration)))
                            except (OSError,ValueError,TypeError):pass
                            time.sleep(.2)
                        check_cancel(stop)
                        if p.returncode:
                            err.seek(max(0,err.seek(0,2)-3500))
                            raise MediaError(err.read().decode("utf-8","replace"))
                    finally:
                        if p.poll() is None:p.kill();p.wait()
                try:rows=reactions.sanitize_segments(json.loads(result.read_text(encoding="utf-8")),media.duration)
                except (OSError,ValueError,TypeError) as e:raise MediaError("Не удалось прочитать результат Whisper: "+str(e))
                progress(1);return rows
            except MediaError as e:
                if dev=="cpu": raise
                log("CUDA-речь недоступна, повтор на CPU: "+str(e))
def analyze(media, game_track=0, mic_track=0, count=8, length=30, use_ocr=False, use_speech=False, model="small", device="cuda", stop=None, progress=lambda p,s:None, log=lambda s:None, profile="balanced", adaptive=True, threshold=.07, deep_ocr=False, cache=None, markers=None, preferences=None, gpu_decode=False,min_score=0,sound_folder=None,sound_threshold=.91,trace=None,speech_language="auto",max_clip=0,ocr_region="full",ocr_step=8,ranker="smart",audit=None,detect_episodes=False,fast_audio=False,smart_context=False,use_chapters=False,guard_crosstalk=False,guard_motion=False,detect_killfeed=True):
    if profile not in ranking.PROFILES or not 1<=count<=100 or not math.isfinite(length) or length<=0 or not 0<=min_score<=100: raise ValueError("Некорректные параметры анализа")
    if ranker not in ("smart","legacy"):raise ValueError("Неизвестный алгоритм отбора")
    if ocr_region not in ("full","banner") or ocr_step not in (2,4,8):raise ValueError("Некорректный режим OCR")
    if speech_language not in ("auto","ru","en") or not math.isfinite(max_clip) or max_clip<0:raise ValueError("Некорректный язык или лимит длины")
    if not media.audio:game_track=mic_track=None
    for track in (game_track,mic_track):
        if track is not None and (not isinstance(track,int) or not 0<=track<len(media.audio)):raise ValueError("Нет выбранной аудиодорожки анализа")
    source_path=Path(media.path);before=source_path.stat() if source_path.is_file() else None
    n=max(1,math.ceil(media.duration))
    duration=min(float(length),media.duration,max_clip if max_clip else media.duration)
    def stage(a,b,s): return lambda p:progress(a+(b-a)*p,s)
    def cached(key,fn,message,end):
        check_cancel(stop)
        result=cache.get(key) if cache else None
        valid=isinstance(result,list)
        if valid and key[0] in ("audio","motion","mic-envelope"):valid=all(isinstance(x,(int,float)) and math.isfinite(x) for x in result)
        if valid and key[0]=="motion-guard-v1":valid=motionguard.valid(result,n)
        if valid and key[0]=="speech":valid=all(isinstance(x,dict) and {"start","end","text"}<=x.keys() for x in result)
        if valid:
            log("Кэш: "+message); progress(end,message+" • из кэша"); return result
        result=fn()
        if cache:
            try: cache.put(key,result)
            except OSError as e: log("Кэш пропущен: "+str(e))
        return result
    acoustic_hits=[]
    extra_mic=detect_episodes and mic_track is not None and mic_track!=game_track
    tracks=list(dict.fromkeys(t for t in (game_track,mic_track) if t is not None))
    bundle=None;copy_evidence=[];mic_residual_db=[]
    guard=bool(guard_crosstalk and fast_audio and game_track is not None and mic_track is not None and game_track!=mic_track)
    if fast_audio and tracks:
        try:
            args=(media,tracks,mic_track if extra_mic or guard else None,cache,stop,stage(0,.50 if extra_mic else .45,"Совместный анализ аудио"),log)
            bundle=audioscan.cached_scan(*args,guard=True) if guard else audioscan.cached_scan(*args)
        except (MediaError,OSError) as e:log("Совместный анализ недоступен, отдельные дорожки: "+str(e))
    if bundle is not None:
        raw,envelope=bundle[:2]
        corrected=bundle[2] if guard and len(bundle)>2 else None
        if corrected:
            raw=dict(raw);raw[mic_track]=corrected["levels"];envelope=corrected["envelope"];copy_evidence=corrected["copy"];mic_residual_db=corrected["levels"]
            log(f"Дублированный звук игры: скорректировано {sum(x>0 for x in copy_evidence)} сек. (только анализ)")
        elif guard:log("Проверка дублирования недоступна (нужен NumPy); используются исходные признаки")
        game=normalize(raw[game_track],8) if game_track is not None else []
        mic=normalize(raw[mic_track],10) if mic_track is not None and mic_track!=game_track else []
        if corrected:
            # Tiny quantization residuals over digital silence must not become
            # prominent after relative normalization. Only gate qualified copied blocks.
            mic=[min(v,max(0,(raw[mic_track][i]+60)/20)) if i<len(copy_evidence) and copy_evidence[i]>0 else v for i,v in enumerate(mic)]
        if extra_mic:acoustic_hits=episodes.acoustic(envelope,media.duration,check=lambda:check_cancel(stop))
    else:
        game=normalize(cached(["audio",game_track,"timeline-v2"],lambda:audio_levels(media,game_track,stop,stage(0,.25,"Звук игры")),"Звук игры",.25),8) if game_track is not None else []
        mic=normalize(cached(["audio",mic_track,"timeline-v2"],lambda:audio_levels(media,mic_track,stop,stage(.25,.45,"Микрофон")),"Микрофон",.45),10) if mic_track is not None and mic_track!=game_track else []
        if extra_mic:
            try:
                envelope=cached(["mic-envelope",mic_track,episodes.ACOUSTIC_RATE],lambda:mic_envelope(media,mic_track,stop,stage(.45,.50,"Реакции микрофона")),"Реакции микрофона",.50)
                acoustic_hits=episodes.acoustic(envelope,media.duration,check=lambda:check_cancel(stop))
            except MediaError as e:log("Акустические реакции пропущены: "+str(e))
    motion_rows=[];motion_raw=[]
    if guard_motion and motionguard.available():
        try:
            motion_rows=cached(["motion-guard-v1",gpu_decode],lambda:motion_levels(media,stop,stage(.50 if extra_mic else .45,.7,"Движение с компенсацией камеры"),gpu_decode,log,guard=True),"Движение с компенсацией камеры",.7)
            if not motionguard.valid(motion_rows,n):raise MediaError("Неполный анализ движения")
            motion_raw=normalize([x["raw"] for x in motion_rows],8)
            motion=motionguard.correct(motion_rows)
            log(f"Компенсация движения: сдвиг {sum(x['camera'] for x in motion_rows)} сек., свет {sum(x['flash'] for x in motion_rows)} сек.")
        except (MediaError,OSError) as exc:
            motion_rows=[];motion_raw=[]
            log("Компенсация камеры недоступна: "+str(exc))
    elif guard_motion:log("Компенсация камеры недоступна (нужен NumPy); обычный анализ движения")
    if not motion_rows:
        motion=normalize(cached(["motion",gpu_decode],lambda:motion_levels(media,stop,stage(.50 if extra_mic else .45,.7,"Движение в кадре"),gpu_decode,log),"Движение",.7),8)
    if ranker=="smart":
        evidence,quality_details=selection.smart_evidence(game,mic,motion,n,profile,preferences)
        peaks=selection.smart_peaks(evidence,duration,count,threshold,profile)
    else:
        evidence=ranking.evidence(game,mic,motion,n,profile,preferences);quality_details=[{} for _ in evidence]
        peaks=ranking.candidate_peaks(evidence,duration,count,threshold)
    combat_hits=episodes.combat(game,motion,media.duration,check=lambda:check_cancel(stop),target=duration,recall=(profile=="dota")) if detect_episodes else []
    killfeed_hits=[];killfeed_ocr_events={}
    if detect_killfeed and source_path.is_file():
        try:
            kf_levels=cached(["killfeed-region-v1"],lambda:killfeed_levels(media,stop,stage(.70,.75,"Лента убийств Dota 2")),"Лента убийств Dota 2",.75)
            killfeed_hits=killfeed.detect(kf_levels,media.duration)
            log(f"Kill feed: обнаружено изменений области HUD — {len(killfeed_hits)} (кандидаты, не подтверждённые убийства)")
            # If Tesseract is installed, inspect only the strongest HUD changes.
            # This avoids a costly full-match OCR pass and does not require the
            # separate general OCR setting. OCR can label a possible kill, but
            # cannot reliably identify which player made it.
            if killfeed_hits and not use_ocr:
                try:
                    detector=DotaOCR(cache,"killfeed")
                    sample_hits=sorted(killfeed_hits,key=lambda h:(-h["strength"],h["time"]))[:80]
                    killfeed_ocr_events=detector.detect(media,[h["time"] for h in sample_hits],stop,stage(.75,.80,"Проверка kill feed OCR"),offsets=(0,))
                    confirmed=sum(bool(v) for v in killfeed_ocr_events.values())
                    log(f"Kill feed OCR: текстовые совпадения {confirmed}/{len(sample_hits)}; имена игроков не подтверждаются")
                except MediaError as ocr_error:
                    if "Не найден tesseract" in str(ocr_error):log("Kill feed OCR пропущен: установите Tesseract для локального распознавания текста")
                    else:log("Kill feed OCR пропущен: "+str(ocr_error))
        except (MediaError,OSError,ValueError) as e:log("Сканирование kill feed пропущено: "+str(e))
    def attach_hits(hits,exact=False):
        found={}
        for hit in hits:
            t=max(0,min(n-1,int(hit["time"])))
            near=min(peaks,key=lambda p:abs(p[1]-t),default=None)
            if not exact and near and abs(near[1]-t)<=min(3,duration*.20):t=near[1]
            elif not any(p[1]==t for p in peaks):peaks.append(evidence[t])
            if t not in found or hit["strength"]>found[t]["strength"]:found[t]=hit
        return found
    combat_events=attach_hits(combat_hits,exact=True);acoustic_events=attach_hits(acoustic_hits)
    killfeed_events=attach_hits(killfeed_hits,exact=True)
    paired_reactions={t:r for t,h in combat_events.items() if (r:=episodes.aftermath(h,acoustic_hits)) is not None}
    audio_events={};audio_anchors={}
    if sound_folder and game_track is not None:
        try:
            hits=soundmatch.search(media,game_track,sound_folder,stop,lambda p,s:progress(.7+.07*p,s),log,cache,sound_threshold)
            for hit in hits:
                t=max(0,min(n-1,round(hit["time"])))
                near=min(peaks,key=lambda p:abs(p[1]-t),default=None)
                if near and abs(near[1]-t)<=2:t=near[1]
                elif not any(p[1]==t for p in peaks):peaks.append(evidence[t])
                audio_events.setdefault(t,[]).append(hit)
                if t not in audio_anchors or hit["confidence"]>audio_anchors[t]["confidence"]:audio_anchors[t]=hit
        except (MediaError,OSError) as e:log("Звуковые примеры пропущены: "+str(e))
    events={int(t):list(labels) for t,labels in killfeed_ocr_events.items()};ocr_observations=[];ocr_ignored=[];ocr_anchors={}
    if use_ocr and (peaks or deep_ocr):
        detector=DotaOCR(cache,ocr_region);base_peaks=list(peaks)
        checked=[p[1] for p in sorted(peaks,key=lambda p:-p[0])[:80]]
        try:
            if checked:
                events=detector.detect(media,checked,stop,stage(.77 if sound_folder else .7,.80 if deep_ocr else .82,"OCR игровых надписей"))
            if deep_ocr:
                # Independent sampling can find text-only events even without a loudness peak.
                sample=[i for i in game_events.sweep_points(media.duration,ocr_step) if all(abs(i-t)>2 for t in checked)]
                extra=detector.detect(media,sample,stop,stage(.80 if sound_folder else .76,.82,"OCR по всей записи"),offsets=(0,))
                for t,labels in extra.items():
                    near=min(peaks,key=lambda p:abs(p[1]-t),default=None)
                    if near and abs(near[1]-t)<max(4,duration*.35):
                        events[near[1]]=list(dict.fromkeys(events.get(near[1],[])+labels))
                    else:
                        peaks.append(evidence[t]); events[t]=labels
        except MediaError as e: log("OCR пропущен: "+str(e))
        if detector.samples:
            # Positive runs get one candidate at first observed time; long
            # persistent text (chat/menu/scoreboard) earns no automatic OCR bonus.
            ocr_observations,ocr_ignored=game_events.temporal_evidence(detector.samples,max(5,min(12,ocr_step+1)) if deep_ocr else 5)
            peaks=base_peaks;events={};peak_times={p[1] for p in peaks}
            for hit in ocr_observations:
                t=max(0,min(n-1,round(hit["time"])))
                if t not in peak_times:peaks.append(evidence[t]);peak_times.add(t)
                events.setdefault(t,[]).append(hit["label"])
                if t not in ocr_anchors or game_events.WEIGHTS[hit["label"]]>ocr_anchors[t][1]:ocr_anchors[t]=(hit["time"],game_events.WEIGHTS[hit["label"]])
            if ocr_ignored:log(f"OCR: пропущено длительно видимых надписей: {len(ocr_ignored)}")
        else:ocr_observations=game_events.consolidate(detector.observations)
    # A persistent on-screen banner changing/disappearing is not a new
    # kill-feed event. Keep independently corroborated activity or accepted OCR.
    if ocr_ignored and killfeed_events:
        suppressed=set()
        for t,hit in killfeed_events.items():
            near_ignored=any(row["time"]-2<=hit["time"]<=row["last"]+max(2,ocr_step) for row in ocr_ignored)
            corroborated=t in events or t in combat_events or t in acoustic_events or max(evidence[t][2:])>.20
            if near_ignored and not corroborated:suppressed.add(t)
        if suppressed:
            for t in suppressed:killfeed_events.pop(t,None)
            peaks=[p for p in peaks if p[1] not in suppressed or p[0]>.07]
            log(f"Kill feed: исключено изменений длительной надписи без подтверждения: {len(suppressed)}")
    segments=[]
    if use_speech and mic_track is not None:
        progress(.83,"Распознавание речи (может занять время)")
        try: segments=cached(["speech",mic_track,model,speech_language,"timeline-v3-confidence"],lambda:speech_segments(media,mic_track,model,device,stop,stage(.83,.96,"Речь"),log,speech_language),"Речь",.96)
        except MediaError as e: log("Речь пропущена: "+str(e))
    # Phrase-based evidence can identify candidates missed by loudness and motion.
    segments=reactions.sanitize_segments(segments,media.duration)
    speech_events={}
    speech_hits=reactions.candidates(segments,mic,media.duration)
    for hit in speech_hits:
        t=max(0,min(n-1,int(hit["time"])))
        near=min(peaks,key=lambda p:abs(p[1]-t),default=None)
        if near and abs(near[1]-t)<=min(3,duration*.25):t=near[1]
        elif not any(p[1]==t for p in peaks):
            row=evidence[t];peaks.append((max(.20,row[0]),*row[1:]))
        if t not in speech_events or hit["strength"]>speech_events[t]["strength"]:speech_events[t]=hit
    chapters=[]
    if use_chapters:
        try:
            chapters=marker_io.embedded(media,stop)
            log(f"Главы записи: {len(chapters)}")
        except (MediaError,ValueError,OSError) as e:log("Главы записи пропущены: "+str(e))
    manual={};manual_times={};manual_source={};manual_weights={}
    for marker in chapters+list(markers or []):
        at=float(marker["time"])
        if not math.isfinite(at) or not 0<=at<media.duration:continue
        t=max(0,min(n-1,round(at)))
        if t not in manual:manual[t]=[];manual_times[t]=at
        manual[t].append(str(marker["label"])[:160]);manual_source[t]=marker.get("source","manual");manual_weights[t]=max(manual_weights.get(t,0),min(1,max(0,float(marker.get("weight",1)))))
        if not any(p[1]==t for p in peaks):peaks.append(evidence[t])
    clips=[]
    speech_index=clipcontext.SpeechIndex(segments)
    for s,t,g,m,v in peaks:
        check_cancel(stop)
        labels=[]
        if g>.25: labels.append("Пик звука игры")
        if m>.25: labels.append("Пик громкости микрофона")
        if v>.25: labels.append("Резкое движение / смена кадра")
        labels+=events.get(t,[])
        if t in killfeed_events:labels.append("Возможное событие в kill feed (визуальная эвристика; игрок не определён)")
        labels += [f"Похожий звук: {h['label']} ({h['confidence']:.0%})" for h in audio_events.get(t,[])]
        labels+=["Метка: "+name for name in manual.get(t,[])]
        ocr_at=ocr_anchors[t][0] if t in ocr_anchors else game_events.anchor_for(t,events.get(t,[]),ocr_observations,max(4,duration*.35))
        anchor=manual_times.get(t,ocr_at if events.get(t) and ocr_observations else audio_anchors.get(t,{}).get("time",speech_events.get(t,{}).get("time",combat_events.get(t,acoustic_events.get(t,killfeed_events.get(t,{}))).get("time",float(t)))))
        start,end=(selection.context_bounds(anchor,duration,media.duration,evidence,adaptive,max_clip) if ranker=="smart" else ranking.choose_bounds(anchor,duration,media.duration,evidence,adaptive,max_clip))
        context={}
        if smart_context and adaptive and ranker=="smart":
            protected=[]
            combat=combat_events.get(t)
            if combat:protected.append((combat["focus_start"],combat["focus_end"],1.6))
            for hit in (acoustic_events.get(t),paired_reactions.get(t)):
                if hit and (hit["start"],hit["end"],.8) not in protected:protected.append((hit["start"],hit["end"],.8))
            if t in speech_events:
                hit=speech_events[t]
                phrase=clipcontext.reaction_span(speech_index,hit["time"],min(duration*1.35,max_clip if max_clip else media.duration))
                if hit.get("timing")=="words":protected.append((hit["start"],hit["end"],1.6))
                if phrase:protected.append(phrase)
                if "setup_start" in hit:protected.append((hit["setup_start"],hit["end"],1.5))
            start,end,context=clipcontext.refine(anchor,(start,end),duration,media.duration,speech_index,protected,max_clip)
            if context["context_adjusted"]:labels.append("Границы уточнены по событию и речи")
        combat=combat_events.get(t)
        if combat:
            start,end=episodes.context_bounds(combat,media.duration,before=12. if profile=="dota" else 8.,after=18. if profile=="dota" else 12.,max_clip=max_clip)
            labels.append("Сохранён полный обнаруженный игровой эпизод с запасом до и после")
        clip_segments=speech_index.query(start,end)
        transcript=" ".join(x["text"] for x in editing.clip_segments(clip_segments,start,end)).strip()
        ocr_bonus=game_events.strength(events.get(t,[]));sound_bonus=.32 if audio_events.get(t) else 0;marker_bonus=.52+.18*manual_weights[t] if t in manual else 0
        killfeed_bonus=(.16+.18*killfeed_events[t]["strength"]) if t in killfeed_events else 0.
        speech_bonus=0.
        hit=speech_events.get(t)
        local_reaction=hit if hit and start<=hit["time"]<=end else max((h for h in speech_hits if start<=h["time"]<=end),key=lambda h:(h["strength"],-abs(h["time"]-anchor)),default=None)
        if local_reaction is not None:
            labels.append("Речь: "+local_reaction["label"]+" (эвристика)")
            speech_bonus=.25*local_reaction["strength"] if local_reaction is hit else .07
        setup_in_clip=bool(local_reaction and "setup_start" in local_reaction and start<=local_reaction["setup_start"] and end>=local_reaction["end"])
        setup_bonus=.06*local_reaction["strength"] if setup_in_clip else 0.
        if setup_in_clip:labels.append("Речь: предшествующая реплика и реакция сохранены (эвристика)")
        combat=combat_events.get(t)
        combat_coverage=0.
        if combat:
            a,b=combat["focus_start"],combat["focus_end"]
            combat_coverage=max(0,min(end,b)-max(start,a))/max(.001,b-a)
        combat_bonus=.14*combat["strength"]*combat_coverage if combat else 0
        # A nearby independent microphone reaction may improve the same clip,
        # only when its observed anchor lies within the resulting boundaries.
        paired=paired_reactions.get(t)
        paired_in_clip=bool(paired and start<=paired["time"]<=end)
        local_acoustic=acoustic_events.get(t)
        if paired_in_clip and (not local_acoustic or not start<=local_acoustic["time"]<=end or paired["strength"]>local_acoustic["strength"]):local_acoustic=paired
        if local_acoustic and not start<=local_acoustic["time"]<=end:local_acoustic=None
        # Avoid double-counting the same spoken reaction.
        acoustic_bonus=(.22 if profile=="reaction" else .18)*local_acoustic["strength"] if local_acoustic else 0
        if speech_bonus:acoustic_bonus*=.45
        if combat and combat_coverage>0:labels.append("Эпизод: совместный звук и движение (не подтверждённая драка)")
        if local_acoustic:labels.append("Микрофон: "+local_acoustic["label"]+" (эвристика)")
        if paired_in_clip:labels.append("Реакция микрофона рядом с игровой активностью (не доказана связь)")
        bonus=ocr_bonus+sound_bonus+marker_bonus+speech_bonus+setup_bonus+combat_bonus+acoustic_bonus+killfeed_bonus
        seed=max(0,s-evidence[t][0]);breakdown={**quality_details[t],**context,"signal_points":round((s-seed)*100,2),"ocr_points":round(ocr_bonus*100,2),"sound_points":round(sound_bonus*100,2),"marker_points":round(marker_bonus*100,2),"speech_points":round((speech_bonus+setup_bonus+seed)*100,2),"speech_setup_points":round(setup_bonus*100,2),"combat_points":round(combat_bonus*100,2),"acoustic_points":round(acoustic_bonus*100,2),"killfeed_points":round(killfeed_bonus*100,2),"total_before_cap":round((s+bonus)*100,2)}
        if combat:
            breakdown.update(combat_start=combat["start"],combat_end=combat["end"],combat_focus_start=combat["focus_start"],combat_focus_end=combat["focus_end"],combat_focus_coverage=round(combat_coverage,4),combat_active_seconds=combat["active_seconds"],combat_contrast=combat["contrast"],nearby_mic_reaction=paired_in_clip)
        if local_reaction:
            breakdown["speech_word_timing"]=local_reaction.get("timing")=="words"
            if "setup_start" in local_reaction:breakdown.update(speech_setup_start=local_reaction["setup_start"],speech_setup_end=local_reaction["setup_end"],speech_setup_in_clip=setup_in_clip)
        if any(copy_evidence[max(0,int(start)):math.ceil(end)]):
            breakdown["duplicate_game_audio_seconds"]=sum(v>0 for v in copy_evidence[max(0,int(start)):math.ceil(end)])
            labels.append("Дублирование звука игры в микрофоне: скорректирован анализ")
        if t<len(motion_rows) and motion_raw[t]-v>.05:
            breakdown.update(motion_before_guard=round(motion_raw[t],4),motion_after_guard=round(v,4),camera_shift_corrected=motion_rows[t]["camera"],uniform_flash_corrected=motion_rows[t]["flash"])
            labels.append("Глобальное изменение кадра: вес движения уменьшен")
        if breakdown.get("isolated_penalty",0)>0:labels.append("Одиночный всплеск: понижен вес")
        clips.append(Clip(round(start,2),round(end,2),min(100,round((s+bonus)*100)),labels or ["Изменение сигнала"],transcript,("Событие матча" if manual_source.get(t)=="replay" else "Ручная метка" if t in manual else "Звуковое совпадение" if t in audio_events else "Событие Dota" if events.get(t) else "Возможное событие kill feed" if t in killfeed_events else "Игровой эпизод?" if combat and combat_coverage>0 else "Реакция / звук?" if local_acoustic else "Реакция / юмор?" if local_reaction else ranking.category(g,m,v,events.get(t),"")),segments=clip_segments,anchor=anchor,signals=[g,m,v],score_details=breakdown))
    chosen,decisions=selection.choose(clips,count,min_score,ranker)
    result=[clips[i] for i in chosen]
    if cache and not cache.current(): raise MediaError("Исходная запись изменилась во время анализа. Откройте завершённую запись заново.")
    if before:
        try:after=source_path.stat()
        except OSError:raise MediaError("Исходная запись исчезла во время анализа")
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise MediaError("Исходная запись изменилась во время анализа")
    if audit is not None:audit(selection.audit(clips,decisions))
    if trace is not None:trace({"game":game,"mic":mic,"motion":motion,**({"motion_raw":motion_raw,"motion_guard":motion_rows} if motion_rows else {}),**({"speech":segments,"speech_reactions":[{"time":h["time"],"timing":h["timing"],"strength":h["strength"],**({k:h[k] for k in ("setup_start","setup_end")} if "setup_start" in h else {})} for h in speech_hits]} if use_speech else {}),**({"events":ocr_observations,"ocr_ignored":ocr_ignored} if use_ocr else {}),**({"episodes":combat_hits,"acoustic":acoustic_hits} if detect_episodes else {}),**({"killfeed":killfeed_hits} if detect_killfeed else {}),**({"chapters":chapters} if use_chapters else {}),**({"duplicate_audio":copy_evidence,"mic_residual_db":mic_residual_db} if copy_evidence else {})})
    progress(1,"Анализ завершён")
    return result
def validate_clip(media,start,end):
    if not all(map(math.isfinite,(start,end))) or not (0<=start<end<=media.duration+.01):
        raise ValueError("Границы должны быть внутри записи, конец позже начала")
def preview_png(media,at,stop=None,layout=None,max_width=None,max_height=None,position=None,zoom=1):
    if layout:
        w=max_width or 270;h=max_height or 480
        graph=filter_video(layout,30,position=position,zoom=zoom)+";[v]scale=%d:%d:force_original_aspect_ratio=decrease[preview]"%(w,h)
        return run(ffmpeg("-ss",str(max(0,min(at,media.duration-.1))),"-threads","2","-i",media.path,"-filter_complex_threads","2","-filter_complex",graph,"-map","[preview]","-frames:v","1","-c:v","png","-f","image2pipe","pipe:1"),stop,timeout=30)
    scale=f"scale={max_width or 640}:{max_height or 360}:force_original_aspect_ratio=decrease" if max_width or max_height else "scale=640:-2"
    return run(ffmpeg("-ss",str(max(0,min(at,media.duration-.1))),"-threads","2","-i",media.path,"-frames:v","1","-filter_threads","1","-vf",scale,"-c:v","png","-f","image2pipe","pipe:1"),stop,timeout=30)
def focus_points(media,start,end,stop=None,smart=False):
    data=pipe_blocks(ffmpeg("-ss",str(start),"-i",media.path,"-t",str(end-start),"-an","-vf",f"fps={2 if smart else 1},scale=64:36,format=gray","-f","rawvideo","pipe:1"),2304,stop)
    return focus.smart_path(data) if smart else focus.path_from_frames(data)
def filter_video(layout, fps=60, points=None,position=None,zoom=1):
    if layout not in framing.LAYOUTS:raise ValueError("Неизвестная компоновка")
    px,py=framing.crop_expression(position)
    zoom=framing.zoom_value(zoom)
    def crop(w,h,x,y):
        # Crop at source resolution BEFORE upscaling. Avoid scaling a wide 2K
        # frame to 6K merely to throw away most pixels in vertical export.
        cw=f"max(2,trunc(min(iw,ih*{w/h:.8f})/{zoom:.6f}/2)*2)"
        ch=f"max(2,trunc(min(ih,iw*{h/w:.8f})/{zoom:.6f}/2)*2)"
        return f"crop=w='{cw}':h='{ch}':x='{x}':y='{y}',scale={w}:{h}"
    if layout=="follow":
        x=px if position is not None else focus.expression(points)
        return f"[0:v]{crop(1080,1920,x,py)},setsar=1,fps={fps}[v]"
    if layout in ("dual","smart_dual"):
        if layout=="smart_dual" and position is None:px=focus.expression(points)
        return (f"[0:v]split=2[a][b];[a]{crop(1080,960,px,py)}[top];"
                "[b]scale=1080:608:force_original_aspect_ratio=decrease,pad=1080:608:(ow-iw)/2:(oh-ih)/2:color=0x100b1a[overview];"
                "[top]pad=1080:1920:0:160:color=0x100b1a[canvas];"
                f"[canvas][overview]overlay=0:1130,setsar=1,fps={fps}[v]")
    if layout=="crop":
        return f"[0:v]{crop(1080,1920,px,py)},setsar=1,fps={fps}[v]"
    return ("[0:v]split=2[bg][fg];[bg]scale=540:960:force_original_aspect_ratio=increase,"
            "crop=540:960,boxblur=18:3,scale=1080:1920[back];"
            "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[front];"
            f"[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={fps}[v]")
def ensure_free_space(directory,minimum=64*1024*1024):
    free=shutil.disk_usage(directory).free
    if free<minimum:raise MediaError("Недостаточно свободного места для экспорта (менее 64 МБ). Освободите место и повторите.")
    return free

def verify_render(path,duration,stop=None):
    run(ffmpeg("-xerror","-i",path,"-map","0:v:0","-map","0:a?","-f","null","-"),stop,timeout=max(120,duration*8))

def export(media,start,end,dest,layout="fit",audio_track=0,nvenc=True,stop=None,progress=lambda p,s:None,log=lambda s:None, *, segments=None, subtitles=False, mix_tracks=None, game_gain=.75, mic_gain=1, fps=60, caption_style="classic", caption_words=True, srt=False, quality="balanced", fade=False,resolution="1080",title="",title_duration=3,caption_position="bottom",position=None,audio_profile="off",mic_track=None,verify_decode=False,brand="",force_audio=False,loudness_target="off",tracking=None,zoom=1):
    validate_clip(media,start,end)
    source=Path(media.path);source_stat=source.stat()
    if fps not in (30,60): raise ValueError("FPS: 30 или 60")
    if str(resolution) not in ("720","1080"):raise ValueError("Разрешение: 720 или 1080")
    if quality not in ("fast","balanced","high"):raise ValueError("Неизвестный профиль качества")
    if str(loudness_target) not in loudness.TARGETS:raise ValueError("Неизвестная цель громкости")
    cq={"fast":24,"balanced":20,"high":17}[quality]
    tracks=list(mix_tracks) if mix_tracks is not None else ([audio_track] if audio_track is not None else [])
    if any(not isinstance(t,int) or not 0<=t<len(media.audio) for t in tracks): raise ValueError("Нет выбранной аудиодорожки")
    dest=Path(dest).resolve()
    if dest.suffix.lower()!=".mp4":raise ValueError("Экспорт поддерживает MP4")
    if dest==Path(media.path).resolve(): raise ValueError("Нельзя перезаписать оригинал")
    if dest.exists(): raise ValueError("Файл назначения уже существует")
    dest.parent.mkdir(parents=True,exist_ok=True)
    ensure_free_space(dest.parent)
    import uuid, tempfile
    temp=dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.tmp.mp4")
    duration=end-start
    position=framing.position(position)
    if audio_profile not in editing.AUDIO_PROFILES:raise ValueError("Неизвестный профиль звука")
    mix_filter=editing.audio_filter(tracks,game_gain,mic_gain,audio_profile,duration) if mix_tracks is not None else None
    single_filter=editing.single_audio_filter(audio_profile,audio_track is not None and audio_track==mic_track,mic_gain)
    if tracks and mix_tracks is None and not single_filter:
        gain=mic_gain if audio_track==mic_track else game_gain
        if not math.isfinite(gain) or not 0<=gain<=2:raise ValueError("Громкость должна быть от 0 до 200%")
        single_filter=f"volume={gain},alimiter=limit=0.95:level=0"
    points=None
    if layout in ("follow","smart_dual") and position is None:
        if tracking is not None:
            from . import target_track
            progress(0,"Слежение за выбранным объектом")
            points,coverage=target_track.scan(media,start,end,tracking,stop)
            log(f"Слежение по внешнему виду: совпадения {coverage:.0%}; при потере удерживается последняя позиция")
            if coverage<.35:log("Низкая уверенность трекера: проверьте результат")
        else:
            progress(0,"Поиск области движения")
            points=focus_points(media,start,end,stop,smart=True)
    workdir=tempfile.TemporaryDirectory()
    try:
        graph=filter_video(layout,fps,points,position,zoom)
        if (subtitles or title or brand) and editing.write_ass(Path(workdir.name)/"captions.ass",segments if subtitles else [],start,end,caption_style,caption_words,title=title,caption_position=caption_position,title_duration=title_duration,brand=brand):
            graph=graph.replace("[v]","[base]")+";[base]ass=captions.ass[v]"
        if str(resolution)=="720":
            graph=graph.replace("[v]","[full]")+";[full]scale=720:1280[v]"
        if fade:
            ft=min(.25,duration/5);at=max(0,duration-ft)
            graph=graph.replace("[v]","[prefade]")+f";[prefade]fade=t=in:st=0:d={ft:.3f},fade=t=out:st={at:.3f}:d={ft:.3f}[v]"
            afade=f"afade=t=in:st=0:d={ft:.3f},afade=t=out:st={at:.3f}:d={ft:.3f}"
        if force_audio and not tracks:graph+=f";anullsrc=r=48000:cl=stereo,atrim=duration={duration:.6f}[silence]"
        leveling=bool(tracks and str(loudness_target)!="off")
        if leveling:
            audio_graph=loudness.source_graph(audio_track,mix_filter,single_filter,duration,afade if fade else "")
            progress(0,"Измерение громкости LUFS (аудио без видео)")
            try:
                metrics=loudness.measure(media.path,start,duration,audio_graph,stop)
                decision=loudness.gain_for(metrics,loudness_target)
                log(loudness.describe(metrics,decision,loudness_target))
                graph+=";"+audio_graph+f";[levelin]volume={decision['gain_db']:.3f}dB[leveled]"
            except (MediaError,ValueError,OSError) as exc:
                # A requested normalization should not silently be omitted.
                raise MediaError("Не удалось измерить громкость; отключите LUFS в настройках или обновите FFmpeg: "+str(exc)) from exc
        elif mix_filter:
            graph+=";"+mix_filter
            if fade:graph+=";[a]"+afade+"[audioout]"
        for encoder in (["h264_nvenc","libx264"] if nvenc else ["libx264"]):
            check_cancel(stop)
            args=ffmpeg("-y","-ss",str(start),"-i",media.path,"-t",str(duration),"-filter_complex_threads","2","-filter_complex",graph,"-map","[v]")
            if leveling:args+=["-map","[leveled]","-c:a","aac","-b:a","192k"]
            elif mix_tracks is not None: args+=["-map","[audioout]" if fade else "[a]","-c:a","aac","-b:a","192k"]
            elif audio_track is not None:
                args+=["-map",f"0:a:{audio_track}","-c:a","aac","-b:a","192k"]
                filters=[x for x in ("aresample=async=1:first_pts=0",single_filter,afade if fade else "",f"apad=whole_dur={duration:.6f}" if force_audio else "") if x]
                if filters:args+=["-af",",".join(filters)]
            elif force_audio:args+=["-map","[silence]","-c:a","aac","-b:a","192k"]
            else: args+=["-an"]
            if force_audio or leveling:args+=["-ar","48000","-ac","2"]
            args+=["-c:v",encoder,"-preset",({"fast":"p3","balanced":"p5","high":"p6"}[quality] if encoder=="h264_nvenc" else {"fast":"ultrafast","balanced":"veryfast","high":"fast"}[quality])]
            args+=(["-rc","vbr","-cq",str(cq),"-b:v","0"] if encoder=="h264_nvenc" else ["-crf",str(cq),"-threads","4"])
            args+=["-pix_fmt","yuv420p","-movflags","+faststart","-progress","pipe:1","-nostats",str(temp)]
            with tempfile.TemporaryFile() as err:
                p=spawn(args,stdout=subprocess.PIPE,stderr=err,cwd=workdir.name)
                # Reader avoids blocking the cancel button.
                import queue
                q=queue.Queue()
                def reader():
                    for line in p.stdout: q.put(line)
                    q.put(None)
                t=threading.Thread(target=reader,daemon=True); t.start()
                try:
                    last=time.monotonic();last_disk=last
                    while True:
                        check_cancel(stop)
                        if time.monotonic()-last_disk>=2:
                            ensure_free_space(dest.parent);last_disk=time.monotonic()
                        try: line=q.get(timeout=.1);last=time.monotonic()
                        except queue.Empty:
                            if time.monotonic()-last>180:raise MediaError("Кодирование не выдаёт прогресс 3 минуты")
                            continue
                        if line is None: break
                        if line.startswith(b"out_time_us="):
                            try: progress(min(.99,int(line.split(b"=")[1])/1e6/duration),f"Экспорт • {encoder}")
                            except ValueError: pass
                    deadline=time.monotonic()+180
                    while p.poll() is None:
                        check_cancel(stop)
                        if time.monotonic()>deadline:raise MediaError("Кодирование не завершилось после закрытия потока")
                        time.sleep(.05)
                    rc=p.returncode
                finally:
                    if p.poll() is None: p.kill()
                    p.wait(); t.join(timeout=2); p.stdout.close()
                if rc==0 and temp.exists() and temp.stat().st_size>0:
                    check_cancel(stop)
                    expected=(720,1280) if str(resolution)=="720" else (1080,1920)
                    try:
                        rendered=probe(temp,stop)
                        if ((rendered.width,rendered.height)!=expected or abs(rendered.duration-duration)>.6
                            or abs(rendered.fps-fps)>.05 or rendered.video_codec!="h264" or len(rendered.audio)!=(1 if tracks or force_audio else 0)):
                            raise MediaError("Результат экспорта не соответствует размерам, FPS, кодеку, звуку или времени")
                        if verify_decode:
                            progress(.99,"Полное декодирование результата перед сохранением")
                            verify_render(temp,duration,stop)
                    except MediaError as e:
                        if encoder=="libx264":raise
                        log("Проверка результата NVENC не пройдена: "+str(e));temp.unlink(missing_ok=True)
                        progress(0,"Результат NVENC не прошёл проверку, пробуем CPU");continue
                    if dest.exists(): raise MediaError("Файл назначения появился во время экспорта")
                    after=source.stat()
                    if (source_stat.st_size,source_stat.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise MediaError("Исходник изменился во время экспорта")
                    temp.rename(dest)
                    if srt and segments:
                        sidecar=dest.with_suffix(".srt")
                        if not sidecar.exists():
                            try:
                                editing.write_srt(sidecar,segments,start,end,caption_words)
                            except OSError as e:log("SRT не сохранён: "+str(e))
                        else:log("SRT уже существует; не перезаписываю")
                    progress(1,"Экспорт завершён"); return encoder
                err.seek(0); msg=err.read().decode("utf-8","replace")[-3000:]
                log(f"{encoder}: {msg}")
                if encoder=="libx264": raise MediaError(msg or "Экспорт не удался")
                progress(0,"NVENC недоступен, пробуем CPU")
    finally:
        temp.unlink(missing_ok=True)
        workdir.cleanup()

def export_montage(media,clips,dest,layout="fit",audio_track=0,nvenc=True,stop=None,progress=lambda p,s:None,log=lambda s:None,**options):
    """Render same-format pieces, then losslessly concatenate. Atomic final destination."""
    import tempfile,uuid
    dest=Path(dest).resolve()
    if dest.suffix.lower()!=".mp4":raise ValueError("Монтаж поддерживает MP4")
    if not clips:raise ValueError("Нет фрагментов для монтажа")
    if len(clips)>100:raise ValueError("Максимум 100 фрагментов")
    if dest.exists() or dest==Path(media.path).resolve():raise ValueError("Файл назначения уже существует")
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.tmp.mp4")
    source=Path(media.path);source_stat=source.stat()
    merged_segments=[];offset=0
    sidecar=bool(options.pop("srt",False));word_mode=options.get("caption_words",True)
    try:
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".pulseclip_montage_") as folder:
            root=Path(folder); entries=[];hardware_parts=[]
            for i,c in enumerate(clips):
                check_cancel(stop)
                name=f"part_{i:03}.mp4";target=root/name
                effective,pan=framing.resolve(c,layout)
                encoder=export(media,c.start,c.end,target,effective,audio_track,nvenc,stop,lambda p,s:progress((i+p)*.93/len(clips),f"Монтаж {i+1}/{len(clips)} • {s}"),log,segments=c.segments,title=c.title,position=pan,tracking=framing.tracking_target(c),zoom=framing.clip_zoom(c),**options)
                if encoder=="libx264":
                    nvenc=False
                    if hardware_parts:
                        log("NVENC отказал при склейке: предыдущие части перекодируются на CPU для одинаковых параметров H.264")
                        for j in hardware_parts:
                            check_cancel(stop)
                            prev=clips[j];prevfile=root/f"part_{j:03}.mp4";prevfile.unlink()
                            prev_layout,prev_pan=framing.resolve(prev,layout)
                            export(media,prev.start,prev.end,prevfile,prev_layout,audio_track,False,stop,lambda p,s:progress((i+p)*.93/len(clips),"Перекодирование предыдущих частей • CPU"),log,segments=prev.segments,title=prev.title,position=prev_pan,tracking=framing.tracking_target(prev),zoom=framing.clip_zoom(prev),**options)
                        hardware_parts.clear()
                else:hardware_parts.append(i)
                entries.append("file '"+name+"'")
            merged_segments=[];offset=0
            for i,c in enumerate(clips):
                for seg in editing.captions(c.segments,c.start,c.end,word_mode):
                    merged_segments.append({"start":offset+seg["start"],"end":offset+seg["end"],"text":seg["text"]})
                offset+=probe(root/f"part_{i:03}.mp4",stop).duration
            manifest=root/"list.txt";manifest.write_text("\n".join(entries)+"\n",encoding="ascii")
            progress(.95,"Объединение фрагментов")
            run(ffmpeg("-y","-f","concat","-safe","1","-i",str(manifest),"-c","copy","-movflags","+faststart",str(tmp)),stop)
            finished=probe(tmp,stop);check_cancel(stop)
            expected=(720,1280) if str(options.get("resolution","1080"))=="720" else (1080,1920)
            if (finished.width,finished.height)!=expected or finished.video_codec!="h264" or abs(finished.fps-options.get("fps",60))>.05 or abs(finished.duration-offset)>max(.6,len(clips)*.06):
                raise MediaError("Общий ролик не прошёл проверку выходного формата")
            if options.get("verify_decode"):
                progress(.99,"Полное декодирование общего ролика");verify_render(tmp,finished.duration,stop)
            if dest.exists():raise MediaError("Файл назначения появился во время монтажа")
            after=source.stat()
            if (source_stat.st_size,source_stat.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise MediaError("Исходник изменился во время монтажа")
            tmp.rename(dest)
            if sidecar and merged_segments and not dest.with_suffix(".srt").exists():
                try:editing.write_srt(dest.with_suffix(".srt"),merged_segments,0,offset,False)
                except OSError as e:log("SRT не сохранён: "+str(e))
            progress(1,"Монтаж завершён");return str(dest)
    finally:tmp.unlink(missing_ok=True)
