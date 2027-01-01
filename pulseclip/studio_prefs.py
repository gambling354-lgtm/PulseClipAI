"""Small independent settings for Studio; existing legacy settings unchanged."""
from __future__ import annotations
import json, tempfile
from pathlib import Path
from . import storage, playerkills
DEFAULTS={"output":str(Path.home()/"Videos"/"PulseClip"),"watch":"","mode":"hybrid","layout":"fit",
          "nvenc":True,"gpu_decode":True,"speech":False,"speech_device":"cpu","speech_model":"small","subtitles":False,"before":22,"after":18,
          "merge_gap":24,"step":1.0,"quality":"balanced","extra_limit":8,"auto_watch":False,"roi_profiles":{},"personalize":True,"caption_style":"classic","caption_position":"bottom","caption_words":True,"srt":False,"update_folder":"","update_feed":"","auto_updates":True,"game_gain":75,"mic_gain":100,"audio_profile":"off","fade":False,"neural_audio":False,"neural_device":"auto","neural_coverage":"balanced","reaction_sensitivity":"balanced","reaction_limit":20,"game_profile":"dota"}
def validate(data):
    result={**DEFAULTS,"roi_profiles":{}}
    if not isinstance(data,dict):return result
    for k in ("output","watch","update_folder","update_feed"):
        value=data.get(k)
        if isinstance(value,str) and len(value)<=4096:result[k]=value
    for k in ("nvenc","gpu_decode","speech","subtitles","auto_watch","personalize","caption_words","srt","fade","neural_audio","auto_updates"):
        if isinstance(data.get(k),bool):result[k]=data[k]
    enums={"neural_coverage":{"fast","balanced","deep"},"reaction_sensitivity":{"strict","balanced","sensitive"},"mode":{"ocr","auto","match","heuristic","hybrid","voice_hybrid","reactions","smart","gsi"},"layout":{"fit","crop","dual","smart_dual","follow"},
           "game_profile":{"dota","generic"},"neural_device":{"auto","cpu","cuda"},"audio_profile":{"off","speech","duck"},"caption_style":{"classic","pulse","minimal"},"caption_position":{"bottom","middle","top"},"quality":{"fast","balanced","high"},"speech_device":{"cpu","cuda"},"speech_model":{"tiny","base","small","medium"},"step":{.5,1.0,2.0}}
    for k,values in enums.items():
        v=data.get(k)
        try:
            if v in values:result[k]=v
        except TypeError:pass
    if result["mode"]=="match":result["mode"]="ocr"
    for k,lo,hi in (("before",5,60),("after",5,60),("merge_gap",5,45),("extra_limit",0,20),("reaction_limit",5,60),("game_gain",0,200),("mic_gain",0,200)):
        v=data.get(k)
        if type(v) is int and lo<=v<=hi:result[k]=v
    profiles=data.get("roi_profiles")
    if isinstance(profiles,dict):
        for k,v in list(profiles.items())[-12:]:
            if isinstance(k,str) and len(k)<=30:
                try:result["roi_profiles"][k]=list(playerkills.validate_roi(v))
                except (TypeError,ValueError):pass
    return result
def load():
    p=storage.ROOT/"studio_settings.json"
    try:return validate(json.loads(p.read_text(encoding="utf-8-sig")))
    except (OSError,ValueError):return validate({})
def save(data):
    p=storage.ROOT/"studio_settings.json";p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=p.parent,delete=False) as out:
        tmp=Path(out.name);json.dump(validate(data),out,ensure_ascii=False,indent=2)
    try:tmp.replace(p)
    finally:tmp.unlink(missing_ok=True)
