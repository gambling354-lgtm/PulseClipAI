"""Run optional Whisper in a killable child process with atomic status updates."""
import json, sys, time, math
from pathlib import Path

def atomic_json(path, value):
    path=Path(path); tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    tmp.replace(path)

def transcribe(wav,out,model,device,status=None,language="auto"):
    def publish(stage,at=0,duration=0,count=0):
        if status:atomic_json(status,{"stage":stage,"at":at,"duration":duration,"segments":count})
    publish("loading")
    from faster_whisper import WhisperModel
    engine=WhisperModel(model,device=device,compute_type="float16" if device=="cuda" else "int8")
    publish("transcribing")
    segments,info=engine.transcribe(wav, language=None if language=="auto" else language, vad_filter=True, word_timestamps=True)
    duration=float(getattr(info,"duration",0) or 0)
    rows=[];last=0.
    for s in segments:
        row={"start":float(s.start),"end":float(s.end),"text":s.text,"words":[]}
        for key in ("avg_logprob","no_speech_prob","compression_ratio"):
            value=getattr(s,key,None)
            if isinstance(value,(int,float)) and math.isfinite(value):row[key]=float(value)
        for w in (s.words or []):
            if w.start is None or w.end is None:continue
            word={"start":w.start,"end":w.end,"word":w.word}
            prob=getattr(w,"probability",None)
            if isinstance(prob,(float,int)) and math.isfinite(prob) and 0<=prob<=1:word["probability"]=float(prob)
            row["words"].append(word)
        rows.append(row)
        now=time.monotonic()
        if now-last>=.4:
            publish("transcribing",float(s.end),duration,len(rows));last=now
    atomic_json(out,rows)
    publish("done",duration,duration,len(rows))
    return rows

def main():
    wav,out,model,device,*optional=sys.argv[1:]
    return transcribe(wav,out,model,device,optional[0] if optional else None,optional[1] if len(optional)>1 else "auto")
if __name__=="__main__": main()
