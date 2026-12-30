"""Safe subtitle formatting and audio mixing. All time values are source seconds."""
import math
from pathlib import Path
def clip_segments(segments,start,end):
    out=[]
    for x in segments or []:
        try:
            a,b=float(x["start"]),float(x["end"]); text=str(x["text"]).strip()
        except (KeyError,ValueError,TypeError): continue
        if not math.isfinite(a) or not math.isfinite(b) or not text: continue
        # If a cut intersects an automatically timed phrase, retain only the words
        # actually present in the new window. Manual captions have no word timings.
        if (a<start or b>end) and x.get("words"):
            words=[]
            for w in x["words"]:
                try:
                    wa,wb=float(w["start"]),float(w["end"]);word=w["word"]
                    if math.isfinite(wa) and math.isfinite(wb) and wb>wa and isinstance(word,str) and word.strip():words.append((wa,wb,word))
                except (KeyError,ValueError,TypeError):continue
            if words:
                kept=[(wa,wb,word) for wa,wb,word in words if wb>start and wa<end]
                if not kept:continue
                a=max(a,min(wa for wa,wb,word in kept));b=min(b,max(wb for wa,wb,word in kept));text="".join(word for wa,wb,word in kept).strip()
                if not text:continue
        a,b=max(a,start),min(b,end)
        if b>a: out.append({"start":a-start,"end":b-start,"text":text})
    return sorted(out,key=lambda x:x["start"])
def ass_time(seconds):
    n=max(0,round(seconds*100)); h,n=divmod(n,360000); m,n=divmod(n,6000); s,cs=divmod(n,100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"
def ass_text(text):
    # Prevent transcript content from becoming ASS formatting or control syntax.
    return text.replace("\\","／").replace("{","(").replace("}",")").replace("\r"," ").replace("\n"," ").replace("\x00","")
def clean_title(title):
    # Plain text, length limit to avoid giant overlays.
    return " ".join(str(title or "").replace("\x00","").split())[:80]
def clean_brand(brand):
    return clean_title(brand)[:32]

def suggested_title(clip):
    """Neutral evidence labels; neither fictional quotes nor claimed game outcomes."""
    if clip is None:return ""
    if clip.title or clip.title_edited:return clean_title(clip.title)
    category=clip.category
    evidence=clip.score_details or {}
    n=evidence.get("player_kills",0)
    if type(n) is int and n>0:
        if n==1:return "Личное убийство"
        return f"Личные убийства: {n}"
    if evidence.get("voice_reaction") or evidence.get("has_voice_reaction"):return "Реакция в катке"
    if evidence.get("hp_recovery"):return "Возможное спасение на низком HP"
    if category.startswith("Реакция"):return "Реакция в катке"
    if category=="Звуковое совпадение":return "Звуковой момент"
    if category in ("Событие Dota","Событие матча"):return "Игровое событие"
    if category in ("Экшен","Игровой эпизод?"):return "Напряжённый момент"
    if category=="Ручная метка":return "Момент из матча"
    return "Момент из катки"

def write_ass(path,segments,start,end,style="classic",word_mode=True,*,title="",caption_position="bottom",title_duration=3,brand=""):
    title=clean_title(title);brand=clean_brand(brand)
    if caption_position not in ("bottom","middle","top"):raise ValueError("Неизвестная позиция субтитров")
    if not math.isfinite(title_duration) or title_duration<=0:raise ValueError("Некорректная длительность заголовка")
    header="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""
    size,primary,outline,shadow={"classic":(52,"&H00FFFFFF",4,1),"pulse":(60,"&H00F3D0C0",5,2),"minimal":(44,"&H00FFFFFF",2,0)}.get(style,(52,"&H00FFFFFF",4,1))
    align,margin={"bottom":(2,300),"middle":(5,0),"top":(8,420 if title else 170)}[caption_position]
    header+=f"Style: Default,Arial,{size},{primary},&H00FFFFFF,&H00130D20,&HAA120D20,-1,0,0,0,100,100,0,0,1,{outline},{shadow},{align},95,140,{margin},1\n"
    header+="Style: Hook,Arial,66,&H00FFFFFF,&H00FFFFFF,&H002B163D,&HAA120D20,-1,0,0,0,100,100,0,0,1,6,2,8,90,135,125,1\n"
    header+="Style: Brand,Arial,34,&H00FFFFFF,&H00FFFFFF,&H003B2054,&HAA120D20,-1,0,0,0,100,100,0,0,1,3,1,1,80,180,185,1\n"
    header+="[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    lines=[]
    if title and end>start:
        lines.append(f"Dialogue: 1,{ass_time(0)},{ass_time(min(end-start,title_duration))},Hook,,0,0,0,,{ass_text(title)}")
    if brand and end>start:
        lines.append(f"Dialogue: 2,{ass_time(0)},{ass_time(end-start)},Brand,,0,0,0,,{ass_text(brand)}")
    for s in captions(segments,start,end,word_mode):
        lines.append(f"Dialogue: 0,{ass_time(s['start'])},{ass_time(s['end'])},Default,,0,0,0,,{ass_text(s['text'])}")
    Path(path).write_text(header+"\n".join(lines)+"\n",encoding="utf-8-sig")
    return len(lines)
AUDIO_PROFILES=("off","speech","duck")
def mic_chain(profile):
    if profile not in AUDIO_PROFILES:raise ValueError("Неизвестный профиль звука")
    if profile=="off":return ""
    # Speech cleanup is deliberately mild: removes low rumble and reduces loud peaks.
    return "highpass=f=80,acompressor=threshold=0.125:ratio=3:attack=15:release=200:makeup=1.3"
def audio_filter(tracks,game_gain=.75,mic_gain=1,profile="off",duration=None):
    if len(tracks)!=2 or tracks[0]==tracks[1]: raise ValueError("Для микса нужны две разные дорожки")
    if not all(math.isfinite(x) and 0<=x<=2 for x in (game_gain,mic_gain)): raise ValueError("Громкость должна быть от 0 до 200%")
    chain=mic_chain(profile)
    if duration is not None and (not math.isfinite(duration) or duration<=0):raise ValueError("Некорректная длительность аудиомикса")
    pad=f",apad=whole_dur={duration:.6f}" if duration is not None else ""
    sync="aresample=async=1:first_pts=0,"
    if profile=="off":
        return f"[0:a:{tracks[0]}]{sync}volume={game_gain}{pad}[game];[0:a:{tracks[1]}]{sync}volume={mic_gain}{pad}[mic];[game][mic]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0[a]"
    graph=f"[0:a:{tracks[0]}]{sync}volume={game_gain}{pad}[game];[0:a:{tracks[1]}]{sync}{chain},volume={mic_gain}{pad}[mic]"
    if profile=="duck":
        # Separate speech key; attenuate only the game when the microphone is active.
        graph+=";[mic]asplit=2[voice][key];[game][key]sidechaincompress=threshold=0.035:ratio=5:attack=25:release=350[ducked];[ducked][voice]"
    else:graph+=";[game][mic]"
    return graph+"amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0[a]"
def single_audio_filter(profile,is_mic,mic_gain):
    chain=mic_chain(profile)
    if not chain or not is_mic:return ""
    if not math.isfinite(mic_gain) or not 0<=mic_gain<=2:raise ValueError("Громкость должна быть от 0 до 200%")
    return f"{chain},volume={mic_gain},alimiter=limit=0.95:level=0"
def srt_time(seconds):
    n=max(0,round(seconds*1000));h,n=divmod(n,3600000);m,n=divmod(n,60000);s,ms=divmod(n,1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"
def captions(segments,start,end,word_mode=True):
    """Split at actual Whisper word timestamps if available; otherwise preserve phrases."""
    output=[]
    for seg in segments or []:
        words=seg.get("words",[]) if word_mode else []
        if not words:
            output.extend(clip_segments([seg],start,end));continue
        group=[]
        def flush():
            if not group:return
            a=max(start,group[0]["start"]);b=min(end,group[-1]["end"])
            text="".join(x["word"] for x in group).strip()
            if b>a and text:output.append({"start":a-start,"end":b-start,"text":text})
        for w in words:
            try: a,b=float(w["start"]),float(w["end"]);text=str(w["word"])
            except (KeyError,ValueError,TypeError):continue
            if not all(map(math.isfinite,(a,b))) or b<=start or a>=end or b<=a:continue
            if group and (len(group)>=5 or len("".join(x["word"] for x in group)+text)>40 or b-group[0]["start"]>2.8 or a-group[-1]["end"]>.5):
                flush();group=[]
            group.append({"start":a,"end":b,"word":text})
        flush()
    return sorted(output,key=lambda x:x["start"])
def write_srt(path,segments,start,end,word_mode=True):
    lines=[]
    for i,x in enumerate(captions(segments,start,end,word_mode),1):
        text=x["text"].replace("\r"," ").replace("\n"," ").replace("\x00","")
        lines.append(f"{i}\n{srt_time(x['start'])} --> {srt_time(x['end'])}\n{text}\n")
    Path(path).write_text("\n".join(lines),encoding="utf-8-sig")
    return len(lines)

def editable_captions(segments,start,end):
    """Editable relative-time lines; edited output deliberately loses word timing."""
    return "\n".join(f"{x['start']:.2f} | {x['end']:.2f} | {x['text'].replace(chr(10),' ').replace(chr(13),' ')}" for x in clip_segments(segments,start,end))
def parse_caption_lines(text,start,end):
    output=[];duration=end-start
    if len(text)>200000:raise ValueError("Слишком большой текст субтитров")
    for i,line in enumerate(text.splitlines(),1):
        if not line.strip():continue
        row=line.split("|",2)
        if len(row)!=3:raise ValueError(f"Строка {i}: ожидается начало | конец | текст")
        try:a,b=(float(x.strip().replace(",",".")) for x in row[:2])
        except ValueError as e:raise ValueError(f"Строка {i}: время в секундах") from e
        caption=row[2].strip()
        if not all(map(math.isfinite,(a,b))) or not 0<=a<b<=duration+.01 or not caption:
            raise ValueError(f"Строка {i}: проверьте границы и текст")
        output.append({"start":start+a,"end":min(end,start+b),"text":caption})
    return sorted(output,key=lambda x:x["start"])
