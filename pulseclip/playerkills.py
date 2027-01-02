"""Player-specific kill evidence from a calibrated K/D/A HUD or parsed match log.
No audio inference is used to establish a player's kill. OCR remains fallible.
All timestamps here are recording seconds, not game-clock seconds.
"""
from __future__ import annotations
import re, math, hashlib, time
from collections import OrderedDict
from dataclasses import dataclass
from . import core

TRIPLET = re.compile(r"(?<![\d/])\s*(\d{1,2})\s*[/|]\s*(\d{1,2})\s*[/|]\s*(\d{1,2})(?![\d/])")
def parse_kda(text):
    matches=TRIPLET.findall(text)
    if len(matches)!=1:return None
    row=tuple(map(int,matches[0]))
    return row if all(x<=99 for x in row) else None

@dataclass(frozen=True)
class Kill:
    time: float
    count: int=1
    provenance: str="OCR K/D/A"
    uncertainty: float=1.0

class KdaTracker:
    """Requires two consistent observations. Reject decreases and implausible jumps.
    A gap yields an approximate time and is explicitly recorded as uncertainty.
    A persistent reset starts a new baseline, never generates a kill.
    """
    def __init__(self, confirmation=2, step=1.0):
        self.confirmation=confirmation;self.step=step;self.baseline=None
        self.last_good=None;self.candidate=None;self.first=None;self.repeats=0;self.missing=0
        from .participation import Tracker
        self.participation=Tracker(step)
        self.events=[];self.valid=0;self.total=0;self.resets=0;self.unlocalized=[];self.initial_kda=None;self.aux_glitches=0
    def _clear(self):
        self.candidate=None;self.first=None;self.repeats=0;self.missing=0
    def _small_transition(self,value):
        if self.baseline is None:return True
        delta=[a-b for a,b in zip(value,self.baseline)]
        return all(x>=0 for x in delta) and delta[0]<=2
    def observe(self,t,value):
        self.total+=1
        self.participation.observe(t,value)
        if value is None:
            # One unreadable frame is common with spell effects or compression.
            # It may interrupt a small, otherwise consistent transition. Large
            # jumps and resets still require uninterrupted exact confirmations.
            if self.candidate is not None and not self.missing and self._small_transition(self.candidate):
                self.missing=1
            else:self._clear()
            return
        self.valid+=1
        if self.baseline is not None and self.last_good is not None:
            # K/D/A OCR often reads an extra neighboring character as part of
            # deaths/assists (0 -> 90). Do not poison otherwise credible kill
            # tracking with physically implausible auxiliary increases.
            gap=max(self.step,t-self.last_good)
            if gap<=12 and 0<=value[0]-self.baseline[0]<=5:
                row=list(value)
                for i,limit in ((1,max(3,math.ceil(gap/4)+2)),(2,max(8,math.ceil(gap/2)+4))):
                    if row[i]-self.baseline[i]>limit:
                        row[i]=self.baseline[i];self.aux_glitches+=1
                value=tuple(row)
        if value==self.baseline:
            self.last_good=t;self._clear();return
        compatible=(self.candidate is not None and self._small_transition(value)
                    and self._small_transition(self.candidate)
                    and self.candidate[0]==value[0]
                    and all(b>=a for a,b in zip(self.candidate,value)))
        if self.candidate==value or compatible:
            self.repeats+=1;self.candidate=value
        else:self.candidate=value;self.first=t;self.repeats=1
        self.missing=0
        if self.repeats<self.confirmation:return
        old=self.baseline
        if old is not None:
            delta=[a-b for a,b in zip(value,old)]
            uncertainty=max(self.step,self.first-self.last_good if self.last_good is not None else self.step)
            if all(x>=0 for x in delta) and 0<delta[0]<=5:
                if delta[0]>=3 and self.repeats<max(3,self.confirmation):return
                if uncertainty<=12:
                    self.events.append(Kill(self.first,delta[0],"OCR K/D/A",uncertainty))
                else:
                    # Keep diagnostics, not invented kill timestamps.
                    self.unlocalized.append({"start":max(0,self.first-uncertainty),"end":self.first,
                                             "count":delta[0]})
            elif any(x<0 for x in delta) or delta[0]>5:
                if self.repeats<max(6,self.confirmation):return
                self.resets+=1
        if self.initial_kda is None:self.initial_kda=value
        self.baseline=value; self.last_good=t;self._clear()

def review_intervals(rows,duration):
    """Validate gap diagnostics before displaying or turning them into drafts."""
    if not isinstance(rows,list):return []
    out=[]
    for row in rows:
        try:
            a,b=float(row["start"]),float(row["end"]);count=row["count"]
            if not (math.isfinite(a) and math.isfinite(b) and 0<=a<b<=duration
                    and type(count) is int and 1<=count<=5):continue
            out.append({"start":a,"end":b,"count":count})
        except (ValueError,TypeError,KeyError,OverflowError):continue
    return sorted(out,key=lambda r:r["start"])

def review_clip(row,duration):
    """Explicitly requested manual draft, not a confirmed kill."""
    rows=review_intervals([row],duration)
    if not rows:raise ValueError("Нет корректного интервала")
    r=rows[0];a=max(0,r["start"]-5);b=min(duration,r["end"]+5)
    if b-a>90:raise ValueError("Интервал слишком длинный. Перейдите к началу и выберите границы вручную.")
    return core.Clip(a,b,0,["Неуточнённый скачок K/D/A; время события неизвестно, проверьте видео."],
                     category="На проверку • K/D/A",manual=True,
                     score_details={"kda_review":True,"review_start":r["start"],"review_end":r["end"],"possible_kills":r["count"]})


def match_kills(data,player,offset,duration):
    if not isinstance(data,dict):raise ValueError("Неверный формат матча")
    players=data.get("players")
    if not isinstance(players,list) or not 0<=player<len(players):raise ValueError("Выберите своего игрока")
    p=players[player]; rows=p.get("kills_log")
    if not isinstance(rows,list):raise ValueError("Нет разобранного журнала убийств выбранного игрока")
    if not math.isfinite(offset):raise ValueError("Некорректное смещение")
    result=[]
    for row in rows:
        if not isinstance(row,dict):continue
        # Ignore wards, courier, creeps and other non-hero targets.
        if not str(row.get("key","")).startswith("npc_dota_hero_"):continue
        try:t=float(row["time"])+offset
        except (ValueError,TypeError,KeyError):continue
        if math.isfinite(t) and 0<=t<duration:result.append(Kill(t,1,"Журнал матча",0.0))
    return sorted(result,key=lambda k:k.time)

def build_clips(events,duration,*,before=22.,after=18.,merge_gap=24.,max_span=100.):
    """Cover every localized kill; never drop one due to score or count limits.
    Nearby kills form a single fight, distant ones keep separate context.
    """
    if not math.isfinite(duration) or duration<=0 or not 0<before+after<=max_span:raise ValueError("Границы контекста")
    rows=sorted((e for e in events if 0<=e.time<duration),key=lambda e:e.time)
    groups=[]
    for e in rows:
        if groups and e.time-groups[-1][-1].time<=merge_gap and e.time-groups[-1][0].time+before+after<=max_span:
            groups[-1].append(e)
        else:groups.append([e])
    out=[]
    for group in groups:
        a=max(0,group[0].time-before-max(e.uncertainty for e in group))
        b=min(duration,group[-1].time+after)
        count=sum(e.count for e in group)
        provenance=", ".join(dict.fromkeys(e.provenance for e in group))
        uncertainty=max(e.uncertainty for e in group)
        reasons=[f"Убийств игрока по источнику: {count}",provenance,
                 "Время: "+", ".join(f"{e.time:.1f} с" for e in group)]
        if uncertainty:reasons.append(f"{provenance}: приблизительное время, до {uncertainty:.1f} с неопределённости; проверьте кадр")
        out.append(core.Clip(a,b,min(100,82+count*4),reasons,category="Убийства игрока",anchor=group[0].time,
                         score_details={"player_kills":count,"source":provenance,"times":[e.time for e in group],"event_counts":[e.count for e in group],"uncertainty":uncertainty}))
    return out

def validate_roi(roi):
    if not isinstance(roi,(tuple,list)) or len(roi)!=4:raise ValueError("Выберите область K/D/A")
    x,y,w,h=map(float,roi)
    if not all(math.isfinite(a) for a in (x,y,w,h)) or min(x,y)<0 or w<.008 or h<.006 or x+w>1.00001 or y+h>1.00001 or w>.6 or h>.25:
        raise ValueError("Выделите только строку чисел K/D/A, например 5/2/7")
    return x,y,w,h

def _pixels(media,roi):
    x,y,w,h=validate_roi(roi)
    left=max(0,min(media.width-2,int(x*media.width)))
    top=max(0,min(media.height-2,int(y*media.height)))
    return left,top,max(2,min(media.width-left,int(w*media.width))),max(2,min(media.height-top,int(h*media.height)))

# Current Dota 2 Russian HUD: У/С/П, first line above ДК/НО.
# Relative coordinates from a supplied 16:9 screenshot, not a physical 2K size.
# Leave horizontal room for two-digit counts; adaptive threshold removes scenery.
DOTA_LEFT_ROI=(.036,.054,.078,.023)

def _local_contrast(raw,w,h):
    """High-pass white HUD glyphs against changing scenery; optional NumPy."""
    try:import numpy as np
    except ImportError:return None
    a=np.frombuffer(raw,dtype=np.uint8).reshape(h,w).astype(np.int32)
    radius=max(3,min(12,round(h*.105)))
    padded=np.pad(a,((radius,radius),(radius,radius)),mode="edge")
    integ=np.pad(padded,((1,0),(1,0))).cumsum(0,dtype=np.int32).cumsum(1,dtype=np.int32)
    size=radius*2+1
    total=integ[size:,size:]-integ[:-size,size:]-integ[size:,:-size]+integ[:-size,:-size]
    mask=np.where(a*size*size-total>15*size*size,255,0).astype(np.uint8)
    # Letterbox edges can become vertical strokes and be mistaken for 1 or /.
    guard=max(2,round(w*.035))
    for col in list(range(guard))+list(range(w-guard,w)):
        if np.count_nonzero(mask[:,col])>=h*.55:mask[:,col]=0
    return mask.tobytes()

def _is_left_hud(roi):
    x,y,w,h=roi
    return x<.12 and .025<=y<.12 and w<.17 and h<.065

def _crop_spec(media,roi):
    x,y,w,h=_pixels(media,roi)
    ow=min(640,max(160,w*3));oh=min(180,max(40,h*3))
    vf=f"crop={w}:{h}:{x}:{y},scale={ow}:{oh}:force_original_aspect_ratio=decrease,pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2,format=gray"
    return vf,ow,oh

def _crop_frame(media,roi,at,stop=None,*,gpu=False):
    vf,ow,oh=_crop_spec(media,roi)
    hw=["-hwaccel","cuda","-hwaccel_output_format","cuda"] if gpu else []
    vf=("hwdownload,format=nv12," if gpu else "")+vf
    data=core.run(core.ffmpeg("-ss",at,*hw,"-threads",2,"-i",media.path,"-frames:v",1,
        "-filter_threads",1,"-vf",vf,
        "-c:v","pgm","-f","image2pipe","pipe:1"),stop,timeout=25)
    return data,ow,oh

def _crop_many(media,rois,at,stop=None):
    """Decode one frame once, crop using the unchanged FFmpeg filters.

    A vertical strip of padded grayscale crops is split in memory. Width and
    height are bounded by the existing OCR crop limits, not source resolution.
    """
    if not 2<=len(rois)<=16:raise ValueError("Размер набора HUD")
    specs=[_crop_spec(media,roi) for roi in rois]
    width=max(w for _,w,_ in specs);height=sum(h for _,_,h in specs)
    parts=["[0:v:0]split="+str(len(rois))+"".join(f"[s{i}]" for i in range(len(rois)))]
    for i,(vf,w,h) in enumerate(specs):
        extra=f",pad={width}:{h}:0:0" if w!=width else ""
        parts.append(f"[s{i}]{vf}{extra}[c{i}]")
    parts.append("".join(f"[c{i}]" for i in range(len(rois)))+f"vstack=inputs={len(rois)}[hud]")
    strip=core.run(core.ffmpeg("-ss",at,"-threads",2,"-i",media.path,"-filter_complex_threads",1,
        "-filter_complex",";".join(parts),"-map","[hud]","-frames:v",1,"-c:v","pgm","-f","image2pipe","pipe:1"),stop,timeout=35)
    if len(strip)<width*height:raise core.MediaError("Пустой пакет кадров K/D/A")
    pixels=memoryview(strip)[-width*height:];result={};offset=0
    for roi,(_,w,h) in zip(rois,specs):
        raw=b"".join(pixels[(offset+y)*width:(offset+y)*width+w] for y in range(h))
        result[tuple(roi)]=(f"P5\n{w} {h}\n255\n".encode()+raw,w,h)
        offset+=h
    return result

def read_roi_at(media,roi,at,stop=None,*,gpu=False,prepared=None,ocr_cache=None):
    data,w,h=prepared if prepared is not None else _crop_frame(media,roi,at,stop,gpu=gpu)
    if not data or len(data)<w*h:return None
    exe=core.binary("tesseract")
    raw=data[-w*h:]
    enhanced=_local_contrast(raw,w,h) if _is_left_hud(roi) else None
    if enhanced is None:enhanced=raw.translate(bytes(255 if i>=175 else 0 for i in range(256)))
    header=f"P5\n{w} {h}\n255\n".encode()
    def read(image):
        core.check_cancel(stop)
        if ocr_cache is None:return _ocr_pgm(exe,image,stop)
        key=hashlib.blake2b(image,digest_size=16).digest()
        if key in ocr_cache:
            ocr_cache.move_to_end(key);return ocr_cache[key]
        val=_ocr_pgm(exe,image,stop)
        ocr_cache[key]=val
        if len(ocr_cache)>256:ocr_cache.popitem(last=False)
        return val
    v=read(header+enhanced)
    original=read(header+raw)
    if original is None:return v
    if v is not None and v[0]!=original[0]:return None
    return original
def preflight(media,roi,stop=None,progress=lambda p,s:None,*,at=None,gpu=False,quick=False):
    """Bounded real-frame OCR check before expensive sequential decoding.
    A selected rectangle including the entire left stats panel cannot identify K/D/A.
    Return sampled readings, not an invented guarantee of match accuracy.
    """
    roi=validate_roi(roi)
    x,y,w,h=roi
    if x<.15 and y<.15 and (h>.075 or w>.18):
        return {"ok":False,"samples":[],"readable":0,"gpu":False,"note":"Выделена большая таблица статистики. Обведите только три цифры со слешами в строке У/С/П, без заголовков, второй строки или столбца."}
    upper=max(0.,media.duration-.1)
    times=[]
    if at is not None and math.isfinite(float(at)):
        t=max(0.,min(float(at),upper))
        times.extend([t,max(0.,min(t+2,upper))])
    if not quick or not times:
        times.extend(media.duration*f for f in (.15,.35,.55,.75,.9))
    times=list(dict.fromkeys(round(max(0.,min(t,upper)),2) for t in times))
    readings=[]
    for i,t in enumerate(times):
        core.check_cancel(stop)
        v=read_roi_at(media,roi,t,stop)
        readings.append({"time":t,"value":list(v) if v is not None else None})
        progress((i+1)/max(1,len(times))*.8,f"Проверка K/D/A: {i+1}/{len(times)} кадров")
        # In a long file testing all samples on success is unnecessary. Require
        # at least two readings at distinct times with plausible monotonicity.
        if not quick and i>=2:
            vv=[r for r in sorted(readings,key=lambda r:r["time"]) if r["value"] is not None]
            if len(vv)>=3 and all(all(b>=a for a,b in zip(u["value"],v["value"])) for u,v in zip(vv,vv[1:])):break
    valid=[r for r in sorted(readings,key=lambda r:r["time"]) if r["value"] is not None]
    pairs=_consistent([r["value"] for r in valid],minimum=2)
    ok=bool(pairs) if not quick else bool(valid)
    note=(f"OCR прочитал {len(valid)}/{len(readings)} контрольных кадров." if ok else
          f"OCR прочитал {len(valid)}/{len(readings)} контрольных кадров. Полный поиск не запущен. Выберите только три числа У/С/П на кадре матча или импортируйте журнал матча.")
    gpu_ok=False
    if ok and gpu:
        progress(.90,"Проверка чтения через NVDEC")
        sample=valid[0]
        try:
            g=read_roi_at(media,roi,sample["time"],stop,gpu=True)
            gpu_ok=g is not None and g[0]==sample["value"][0]
        except core.MediaError:pass
        if not gpu_ok:note+=" NVDEC не подтвердил чтение; будет использован CPU."
    progress(1,"Проверка OCR завершена")
    return {"ok":ok,"samples":readings,"readable":len(valid),"gpu":gpu_ok,"note":note}

def _consistent(values,minimum=3):
    """Find a majority monotonic chain, ignoring isolated OCR glitches.
    Still require distinct sampled timestamps; no invented counter values.
    """
    values=[v for v in values if v is not None]
    if len(values)<minimum:return False
    lengths=[]
    for i,v in enumerate(values):
        lengths.append(1+max((lengths[j] for j,u in enumerate(values[:i]) if all(b>=a for a,b in zip(u,v))),default=0))
    return max(lengths)>=max(minimum,math.ceil(.75*len(values)))

def _sample_times(media,at=None):
    upper=max(0.,media.duration-.1)
    # The playhead is useful when the recording starts in a lobby. Also
    # include independent distant frames, not three reads of the same image.
    vals=[]
    if at is not None and math.isfinite(float(at)) and float(at)>0:
        t=min(upper,max(0.,float(at)));vals.extend([t,max(0,t-3),min(upper,t+3)])
    vals.extend(media.duration*f for f in (.10,.25,.42,.60,.78,.90))
    return list(dict.fromkeys(round(min(upper,max(0,t)),2) for t in vals))

def _left_presets():
    # Base geometry from the user's HUD screenshot. OBS scales pixels, while
    # Dota HUD settings may move all three digits relative to the frame.
    yield DOTA_LEFT_ROI
    yield (.036,.054,.044,.023)
    for scale in (.80,1.20,.90,1.10,.70,1.35,1.50):
        yield tuple(x*scale for x in (.037,.054,.052,.023))
    # Some layouts offset the row without scaling the font proportionally.
    for dx,dy in ((-.008,0),(.008,0),(0,-.009),(0,.009)):
        yield (.037+dx,.054+dy,.057,.024)

def _verified_left(media,stop=None,progress=lambda p,s:None,*,at=None):
    """Try known HUD geometry at several UI scales; reject ambiguous readings.
    Early stop on empty crops, full verification before choosing a region.
    """
    times=_sample_times(media,at);presets=list(_left_presets())
    # Keep the common default geometry cheap. For the slower fallback presets
    # reuse a single decoded frame per timestamp rather than seek/decode again.
    from pathlib import Path
    batch_enabled=Path(media.path).is_file()
    prepared={};ocr_cache=OrderedDict() if batch_enabled else None
    for j,roi in enumerate(presets):
        readings=[]
        for i,t in enumerate(times):
            core.check_cancel(stop)
            crop=None
            if j>=2 and batch_enabled:
                if t not in prepared:
                    try:prepared[t]=_crop_many(media,presets[2:],t,stop)
                    except (core.MediaError,OSError,ValueError):
                        batch_enabled=False;prepared.clear()
                crop=prepared.get(t,{}).get(tuple(roi))
            v=read_roi_at(media,roi,t,stop,prepared=crop,ocr_cache=ocr_cache) if ocr_cache is not None else read_roi_at(media,roi,t,stop)
            readings.append((t,v))
            progress((j+(i+1)/len(times))/len(presets),f"Автопоиск K/D/A • область {j+1}/{len(presets)} • кадр {i+1}")
            # Early reject new geometry when none of the first three probes
            # read; original presets still sample across the recording.
            if (j>=2 or (at is not None and float(at)>0)) and i>=2 and not any(v is not None for _,v in readings):
                # A playhead in the lobby yields three nearby blank samples.
                # Never reject a preset until distant parts were checked too.
                sampled=[t for t,_ in readings]
                if max(sampled)>=media.duration*.60 and max(sampled)-min(sampled)>=media.duration*.30:break
            if i>=4 and _consistent([v for _,v in sorted(readings)]):return roi
        if _consistent([v for _,v in sorted(readings)]):return roi
    return None

CHECKPOINT_SCHEMA="player-kda-v10-checkpoint-v1"

def checkpoint_key(roi,step,gpu):
    return [CHECKPOINT_SCHEMA,list(validate_roi(roi)),float(step),"nvdec" if gpu else "cpu"]

class ScanCheckpoint:
    """Atomic prefix of actual OCR observations, keyed by source/ROI/decoder.

    Re-decode from zero on resume to preserve the original frame time grid
    (including VFR). Skip OCR only when exact raw-crop hashes still match.
    Persist only finished observations; do not mark a partial scan complete.
    """
    def __init__(self,cache,media,roi,step,gpu,log):
        self.cache=cache;self.key=checkpoint_key(roi,step,gpu);self.log=log
        self.rows=[];self.prior=[];self.reused=0;self.mismatch=False
        self.last_saved=0;self.last_time=time.monotonic()
        if cache is None:return
        candidate=cache.get(self.key)
        rows=candidate.get("rows") if isinstance(candidate,dict) else None
        maximum=min(100000,math.ceil(media.duration/step)+8)
        if not isinstance(rows,list) or not 1<=len(rows)<=maximum:return
        for row in rows:
            if not isinstance(row,list) or len(row)!=2:return
            digest,val=row
            if not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{32}",digest):return
            if val is not None and (not isinstance(val,list) or len(val)!=3 or any(type(v) is not int or not 0<=v<=99 for v in val)):return
        self.prior=rows
        self.last_saved=len(rows)
    def digest(self,raw):
        return hashlib.blake2b(raw,digest_size=16).hexdigest() if self.cache is not None else None
    def reuse(self,index,digest):
        if self.mismatch or index>=len(self.prior):return False,None
        expected,val=self.prior[index]
        if expected!=digest:
            self.mismatch=True;self.last_saved=0
            self.log(f"K/D/A: кадр {index+1} отличается от кэша; оставшаяся часть перечитывается.")
            return False,None
        self.reused+=1
        return True,tuple(val) if val is not None else None
    def append(self,digest,value):
        if self.cache is not None and len(self.rows)<100000:self.rows.append([digest,list(value) if value is not None else None])
    def save(self,force=False):
        if self.cache is None or not self.rows:return
        count=len(self.rows)
        # Cancellation during prefix verification must not destroy a longer
        # valid previous checkpoint. A changed frame invalidates its suffix.
        if count<=self.last_saved:return
        if not force and count-self.last_saved<30 and time.monotonic()-self.last_time<15:return
        if self.cache.put(self.key,{"rows":self.rows}):
            self.last_saved=count;self.last_time=time.monotonic()

def discard_checkpoints(cache,roi,step):
    if cache is not None:
        for gpu in (False,True):cache.delete(checkpoint_key(roi,step,gpu))

def scan(media,roi,stop=None,progress=lambda p,s:None,*,step=1.0,ocr=None,gpu=False,log=lambda s:None,checkpoint=None):
    """One sequential video decode; bounded crop, OCR cached by exact image hash.
    No full-frame images retained. Tesseract restricted to digits and separators.
    """
    if step not in (.5,1.,2.):raise ValueError("Шаг OCR")
    x,y,w,h=_pixels(media,roi)
    ow=min(640,max(160,w*3));oh=min(180,max(40,h*3))
    # Preserve the aspect ratio with padding, upscale text and improve contrast.
    vf=f"fps={1/step},"+("hwdownload,format=nv12," if gpu else "")+f"crop={w}:{h}:{x}:{y},scale={ow}:{oh}:force_original_aspect_ratio=decrease,pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2,format=gray"
    exe=core.binary("tesseract") if ocr is None else None
    tracker=KdaTracker(step=step);cache=OrderedDict()
    journal=ScanCheckpoint(checkpoint,media,roi,step,gpu,log)
    if journal.prior:
        log(f"K/D/A: найден промежуточный кэш ({len(journal.prior)} кадров); проверяем совпадение исходных кадров.")

    bright=bytes(255 if i>=175 else 0 for i in range(256))
    try:
        hw=["-hwaccel","cuda","-hwaccel_output_format","cuda"] if gpu else []
        for i,raw in enumerate(core.pipe_blocks(core.ffmpeg(*hw,"-threads","4" if not gpu else "2","-i",media.path,"-an","-sn","-filter_threads","1","-vf",vf,"-f","rawvideo","-pix_fmt","gray","pipe:1"),ow*oh,stop)):
            core.check_cancel(stop)
            if len(raw)!=ow*oh:raise core.MediaError("Неполный кадр OCR")
            digest=journal.digest(raw)
            reused,value=journal.reuse(i,digest)
            if reused:
                tracker.observe(i*step,value)
                journal.append(digest,value)
                if i%10==0:progress(min(.99,(i*step)/media.duration),f"K/D/A: восстановление • {i+1}/{len(journal.prior)} кадров")
                continue
            # White HUD digits are often stable despite compression noise. Cache
            # the thresholded representation, falling back to original grayscale
            # when OCR cannot read the binarized crop (e.g. colored/dim text).
            prefix=f"P5\n{ow} {oh}\n255\n".encode()
            value=None;threshold_value=None
            enhanced=_local_contrast(raw,ow,oh) if _is_left_hud(roi) else None
            for variant,image in enumerate((enhanced if enhanced is not None else raw.translate(bright),raw)):
                key=(variant,hashlib.blake2b(image,digest_size=16).digest())
                if key in cache:
                    value=cache[key];cache.move_to_end(key)
                else:
                    value=(ocr(prefix+image) if ocr else _ocr_pgm(exe,prefix+image,stop))
                    cache[key]=value
                    if len(cache)>512:cache.popitem(last=False)
                if variant==0:
                    threshold_value=value
                    # Re-read the original grayscale on changes to the counter.
                    # Never prefer a contradictory kill number simply because
                    # one preprocessing pass gives a higher-contrast result.
                    if value is not None and value==tracker.baseline:break
                else:
                    if value is None:value=threshold_value
                    elif threshold_value is not None and value[0]!=threshold_value[0]:value=None
            tracker.observe(i*step,value)
            journal.append(digest,value)
            journal.save()
            if i%5==0:progress(min(.99,(i*step)/media.duration),f"K/D/A: {tracker.valid}/{i+1} кадров прочитано • {sum(e.count for e in tracker.events)} убийств")
    except core.Cancelled:
        journal.save(force=True)
        if journal.last_saved:log(f"K/D/A: промежуточные данные сохранены • {journal.last_saved} кадров")
        elif journal.rows:log("K/D/A: не удалось сохранить промежуточные данные")
        raise
    except OSError:
        journal.save(force=True)
        raise
    except core.MediaError as e:
        journal.save(force=True)
        if not gpu:raise
        log("NVDEC недоступен для этой записи; повтор на CPU: "+str(e))
        return scan(media,roi,stop,progress,step=step,ocr=ocr,gpu=False,log=log,checkpoint=checkpoint)
    if gpu and tracker.total==0:
        log("NVDEC не выдал кадры; повтор на CPU")
        return scan(media,roi,stop,progress,step=step,ocr=ocr,gpu=False,log=log,checkpoint=checkpoint)
    if tracker.total==0:raise core.MediaError("Декодер не выдал кадры K/D/A")
    if journal.prior and tracker.total<len(journal.prior) and not journal.mismatch:
        raise core.MediaError("Декодер выдал меньше кадров, чем при предыдущем анализе; проверьте запись.")
    journal.save(force=True)
    if journal.reused:log(f"K/D/A: повторный OCR пропущен для {journal.reused} кадров.")
    progress(min(1,tracker.total*step/media.duration),"Сканирование K/D/A завершено")
    return tracker.events,{"frames":tracker.total,"readable":tracker.valid,"resets":tracker.resets,"last_kda":tracker.baseline,"initial_kda":tracker.initial_kda,"aux_glitches":tracker.aux_glitches,"unlocalized":tracker.unlocalized,"unlocalized_kills":sum(x["count"] for x in tracker.unlocalized),"decoder":"NVDEC" if gpu else "CPU","resumed_frames":journal.reused,"participation":tracker.participation.events,"participation_schema":2}

def _ocr_pgm(exe,pgm,stop):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        from pathlib import Path
        f=Path(d)/"hud.pgm";f.write_bytes(pgm)
        raw=core.run([exe,str(f),"stdout","-l","eng","--psm","7","-c","tessedit_char_whitelist=0123456789/|"],stop,timeout=12)
        parsed=parse_kda(raw.decode("utf-8","replace"))
        if parsed is not None:return parsed
        # A slash may merge with the neighboring 7/1. Detect the two diagonal
        # separator shapes and OCR isolated digit groups only on unreadable rows.
        from . import hudlocator
        if hudlocator.available():
            parts=hudlocator.split_digits(pgm)
            if parts:
                result=[]
                for i,part in enumerate(parts):
                    f.write_bytes(part)
                    txt=core.run([exe,str(f),"stdout","-l","eng","--psm","8","-c","tessedit_char_whitelist=0123456789"],stop,timeout=10).decode("utf-8","replace").strip()
                    if not re.fullmatch(r"\d{1,2}",txt):return None
                    result.append(int(txt))
                return tuple(result)
        return None

def _tsv_candidates(tsv,width,height,region):
    """Select unambiguous slash triplets from OCR line text and their boxes."""
    import csv, io
    lines={}
    for row in csv.DictReader(io.StringIO(tsv),delimiter="\t"):
        try:
            if int(row["level"])!=5 or float(row["conf"])<45 or not row["text"].strip():continue
            key=tuple(row[k] for k in ("block_num","par_num","line_num"))
            lines.setdefault(key,[]).append(row)
        except (ValueError,TypeError,KeyError):continue
    out=[]
    rx,ry,rw,rh=region
    for words in lines.values():
        for i in range(len(words)):
            for j in range(i+1,min(len(words),i+5)+1):
                group=words[i:j];values=parse_kda(" ".join(w["text"] for w in group))
                if values is None or any(not re.fullmatch(r"[\d/|]+",w["text"]) for w in group):continue
                l=min(int(w["left"]) for w in group);t=min(int(w["top"]) for w in group)
                r=max(int(w["left"])+int(w["width"]) for w in group);b=max(int(w["top"])+int(w["height"]) for w in group)
                pad=max(4,(b-t)//3);l=max(0,l-pad);t=max(0,t-pad);r=min(width,r+pad);b=min(height,b+pad)
                roi=(rx+l/width*rw,ry+t/height*rh,(r-l)/width*rw,(b-t)/height*rh)
                try:validate_roi(roi)
                except ValueError:continue
                out.append((roi,values))
    return out

def _discover_region(media,region,stop=None,progress=lambda p,s:None,*,at=None):
    """Experimental automatic HUD localization. Require the same unique location
    on >=3 widely separated frames with plausible monotonic readings.
    If no unique candidate, return None and ask for a calibrated rectangle.
    """
    import tempfile
    from pathlib import Path
    exe=core.binary("tesseract")
    times=sorted(set(_sample_times(media,at)))
    x,y,w,h=_pixels(media,region);ow=max(800,min(1600,w*2));oh=max(1,round(h*ow/w))
    from . import hudlocator
    frames=[];has_numpy=hudlocator.available()
    clusters=[]
    for i,at in enumerate(times):
        core.check_cancel(stop)
        png=core.run(core.ffmpeg("-ss",at,"-threads",2,"-i",media.path,"-frames:v",1,"-filter_threads",1,"-vf",f"crop={w}:{h}:{x}:{y},scale={ow}:{oh},format=gray","-c:v","pgm","-f","image2pipe","pipe:1"),stop,timeout=30)
        if has_numpy:
            import numpy as np
            # FFmpeg PGM payload is exactly width×height gray bytes at end.
            if len(png)>=ow*oh:frames.append(np.frombuffer(png[-ow*oh:],dtype=np.uint8).reshape(oh,ow))
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"hud.pgm";f.write_bytes(png)
            tsv=core.run([exe,str(f),"stdout","-l","eng","--psm","11","tsv"],stop,timeout=20).decode("utf-8","replace")
        for roi,val in _tsv_candidates(tsv,ow,oh,region):
            hit=next((c for c in clusters if abs(c[0][0]-roi[0])<.025 and abs(c[0][1]-roi[1])<.018),None)
            if hit is None:clusters.append([roi,{i:val}])
            else:
                hit[1][i]=val
                a=hit[0];left=min(a[0],roi[0]);top=min(a[1],roi[1])
                hit[0]=(left,top,max(a[0]+a[2],roi[0]+roi[2])-left,max(a[1]+a[3],roi[1]+roi[3])-top)
        progress(.60*(i+1)/len(times),"Поиск строки K/D/A на кадрах")
    viable=[]
    for roi,vals in clusters:
        ordered=[vals[j] for j in sorted(vals)]
        if _consistent(ordered):
            try:viable.append(validate_roi(roi))
            except ValueError:pass
    if len(viable)==1:
        progress(1,"Область K/D/A найдена")
        return viable[0]
    if len(viable)>1:return None
    if has_numpy and len(frames)>=3:
        if clusters:
            progress(.65,"Перепроверка частично распознанных цифр")
            retry=hudlocator.verify_text_clusters(frames,region,clusters,lambda p:_ocr_pgm(exe,p,stop),stop)
            if retry is not None:
                progress(1,"Область K/D/A найдена")
                return retry
        return hudlocator.verify_candidates(frames,region,lambda p:_ocr_pgm(exe,p,stop),stop,lambda p,s:progress(.70+.30*p,s))
    return None

def discover(media,stop=None,progress=lambda p,s:None,*,at=None):
    """Try the current left HUD before generalized searches on both sides."""
    roi=_verified_left(media,stop,lambda p,s:progress(p*.45,s),at=at)
    if roi is not None:
        progress(1,"K/D/A найден слева сверху")
        return roi
    # Wider left search handles modified HUD scaling, while keeping legacy right HUD.
    found=_discover_region(media,(0.,.025,.22,.115),stop,lambda p,s:progress(.45+.30*p,s),at=at)
    if found is not None:return found
    return _discover_region(media,(.48,0,.52,.25),stop,lambda p,s:progress(.75+.25*p,s),at=at)

def validate_profile(media,roi,stop=None):
    """Use the same preprocessing for profile validation as the actual scan."""
    vals=[]
    for f in (.15,.45,.75):
        value=read_roi_at(media,roi,media.duration*f,stop)
        if value is not None:vals.append(value)
    return _consistent(vals,minimum=2)

def raw_match_times(data,player):
    players=data.get("players",[])
    if not isinstance(players,list) or not 0<=player<len(players):raise ValueError("Выберите игрока")
    rows=players[player].get("kills_log")
    if not isinstance(rows,list):raise ValueError("Нет журнала убийств выбранного игрока")
    out=[]
    for row in rows:
        if not isinstance(row,dict) or not str(row.get("key","")).startswith("npc_dota_hero_"):continue
        try:t=float(row["time"])
        except (ValueError,TypeError,KeyError):continue
        if math.isfinite(t):out.append(t)
    return sorted(out)

def align_offset(match_times,video_events,tolerance=3.0):
    """Infer a unique constant offset from independent observed kill timestamps.
    At least three distinct matches required; reject repeated equal-spaced patterns
    and inconsistent pauses/edits. Does not fabricate piecewise pause offsets.
    """
    from statistics import median
    a=sorted(float(x) for x in match_times if math.isfinite(float(x)))
    b=sorted(e.time for e in video_events if e.count==1 and e.uncertainty<=3)
    if len(a)<3 or len(b)<3:return None
    if len(a)>150 or len(b)>150:return None
    def pairs(offset):
        result=[];j=0
        for t in a:
            while j<len(b) and b[j]<t+offset-tolerance:j+=1
            if j<len(b) and abs(b[j]-t-offset)<=tolerance:
                result.append((t,b[j]));j+=1
        return result
    offsets=sorted(set(round(y-x,1) for x in a for y in b))
    ranked=[]
    for offset in offsets:
        matched=pairs(offset)
        if len(matched)<3:continue
        median_offset=median(y-x for x,y in matched)
        residual=sum(abs(y-x-median_offset) for x,y in matched)/len(matched)
        ranked.append((len(matched),-residual,median_offset))
    if not ranked:return None
    ranked.sort(reverse=True);count,_,offset=ranked[0]
    if count<max(3,math.ceil(.80*len(b))):return None
    rival=next((x for x in ranked[1:] if abs(x[2]-offset)>2*tolerance),None)
    if rival and rival[0]>=count-1:return None
    matched=pairs(offset);residual=max(abs(y-x-offset) for x,y in matched)
    return {"offset":float(offset),"matched":len(matched),"observed":len(b),"max_residual":float(residual)}
