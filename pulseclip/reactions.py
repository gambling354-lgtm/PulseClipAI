"""Heuristic speech evidence. No claim to understand humor or game semantics."""
from __future__ import annotations
import re,math
from bisect import bisect_left
RULES=(
    ("Резкая реплика / возможное раздражение",.78,re.compile(r"\b(?:да что такое|да как так|что ты делаешь|что вы делаете|да блин|опять ты|ну почему|как же так|бесит|заебал\w*|сука|what the hell|come on|for fuck.s sake)\b",re.I)),
    ("Смех / экспрессивная реплика",.90,re.compile(r"\b(?:а?х[аa](?:х[аa]){1,}|ха[- ]ха(?:[- ]ха)*|ахах\w*|лол|lmao|lol|ha(?:ha){1,})\b",re.I)),
    ("Удивление",.78,re.compile(r"\b(?:не может быть|что это было|ты это видел|вы это видели|офигеть|ничего себе|жесть|капец|oh my god|no way|what was that|are you kidding)\b",re.I)),
    ("Игровая реакция",.56,re.compile(r"\b(?:как я выжил|как он выжил|как мы выжили|еле выжил|в соло|вот это|в последний момент|один хп|one hp|let.s go|clutch)\b",re.I)),
)
def classify(text):
    matches=[(label,weight) for label,weight,rx in RULES if rx.search(text or "")]
    if not matches:return None
    return max(matches,key=lambda x:x[1])
def sanitize_segments(rows,duration):
    if not isinstance(rows,list):raise ValueError("Ожидался список реплик")
    out=[]
    for row in rows:
        try:
            a,b=float(row["start"]),float(row["end"]);t=row["text"]
            if not isinstance(t,str) or not math.isfinite(a) or not math.isfinite(b) or b<=a or b<=0 or a>=duration or not t.strip():continue
            a=max(0,a);b=min(duration,b)
            words=[]
            for w in row.get("words",[]) or []:
                try:
                    x,y=float(w["start"]),float(w["end"]);word=w["word"]
                    if math.isfinite(x) and math.isfinite(y) and y>x and y>a and x<b and isinstance(word,str):
                        item={"start":max(a,x),"end":min(b,y),"word":word}
                        prob=w.get("probability")
                        if isinstance(prob,(float,int)) and math.isfinite(prob) and 0<=prob<=1:item["probability"]=float(prob)
                        words.append(item)
                except (KeyError,ValueError,TypeError):continue
            item={"start":a,"end":b,"text":t.strip(),"words":words}
            for key in ("avg_logprob","no_speech_prob","compression_ratio"):
                value=row.get(key)
                if isinstance(value,(int,float)) and math.isfinite(value):item[key]=float(value)
            out.append(item)
        except (KeyError,ValueError,TypeError):continue
    return sorted(out,key=lambda x:(x["start"],x["end"]))
def word_events(seg):
    """Match phrases on timestamped words, not the midpoint of a long utterance."""
    words=seg.get("words",[]) or []
    text="";spans=[]
    for w in words:
        token=str(w.get("word","")).strip()
        if not token:continue
        if text:text+=" "
        a=len(text);text+=token;spans.append((a,len(text),w))
    result=[]
    for label,weight,rx in RULES:
        for match in rx.finditer(text):
            hit=[w for a,b,w in spans if a<match.end() and b>match.start()]
            if not hit:continue
            if any(w.get("probability",1)<.20 for w in hit):continue
            a=min(w["start"] for w in hit);b=max(w["end"] for w in hit)
            if seg["start"]<=a<b<=seg["end"]:
                result.append({"time":(a+b)/2,"start":a,"end":b,"label":label,"weight":weight,"timing":"words"})
    return result

SETUP=re.compile(r"\b(?:смотри(?:те)?|подожди(?:те)?|сейчас покажу|спорим|я попробую|watch this|wait|what if)\b",re.I)

def trusted(seg):
    """Confidence is only a conservative gate for ranking, not censorship."""
    logp=seg.get("avg_logprob",0.)
    return not ((seg.get("no_speech_prob",0)>=.70 and logp<=-.8) or (seg.get("compression_ratio",0)>=3.5 and logp<-.5))

def attach_setups(hits,segments,max_gap=4.):
    """A short question/anticipatory utterance before a labeled reaction.
    No speaker identity or semantic joke inference; preserve source-time context.
    """
    rows=sorted((r for r in segments if trusted(r) and 0<r["end"]-r["start"]<=8 and ("?" in r["text"] or SETUP.search(r["text"]))),key=lambda r:r["end"])
    ends=[r["end"] for r in rows]
    for h in hits:
        i=bisect_left(ends,h["start"]+.051)-1
        if i>=0:
            s=rows[i]
            if s["end"]<=h["start"]+.05 and h["start"]-s["end"]<=max_gap and s["start"]<h["start"]:
                h["setup_start"]=s["start"];h["setup_end"]=s["end"]
    return hits

def candidates(segments,mic,duration):
    """Timestamp matching reaction words or fall back to segment time."""
    raw=[]
    for seg in segments:
        result=classify(seg["text"])
        if not result or not trusted(seg):continue
        events=word_events(seg)
        if not events:
            if any(w.get("probability",1)<.20 for w in seg.get("words",[])):continue
            label,weight=result
            a,b=seg["start"],seg["end"]
            events=[{"time":(a+b)/2,"start":a,"end":b,"label":label,"weight":weight,"timing":"segment"}]
        for hit in events:
            at=hit["time"]
            if not 0<=at<duration:continue
            sec=int(at);support=max(mic[max(0,sec-1):sec+2],default=0)
            raw.append({**hit,"strength":min(1.,hit["weight"]*.78+.22*support)})
    hits=[]
    for hit in sorted(raw,key=lambda x:(x["time"],-x["strength"])):
        if hits and hit["time"]-hits[-1]["time"]<3:
            if hit["strength"]>hits[-1]["strength"]:hits[-1]=hit
        else:hits.append(hit)
    return attach_setups(hits,segments)
def search(segments,query="",only_reactions=False):
    terms=query.casefold().split()
    return [(i,s) for i,s in enumerate(segments) if (not only_reactions or classify(s["text"])) and all(t in s["text"].casefold() for t in terms)]
