"""Audio-only loudness measurement and bounded, peak-aware static leveling.

No dynamic loudness processing is applied by the loudnorm analysis filter.
The measured post-mix signal is leveled with one constant gain during export.
"""
from __future__ import annotations
import json, math, re

TARGETS=("off","-18","-16","-14")
PEAK_CEILING=-2.0
MAX_BOOST=12.0

def parse_measurement(stderr):
    text=stderr.decode("utf-8","replace") if isinstance(stderr,bytes) else str(stderr)
    for block in reversed(re.findall(r"\{[^{}]*\}",text,re.S)):
        try:
            row=json.loads(block)
            vals={k:float(row[name]) for k,name in [("integrated_lufs","input_i"),("true_peak_dbtp","input_tp"),("range_lu","input_lra")]}
        except (ValueError,TypeError,KeyError):continue
        # JSON must remain standards-compliant even for digital silence.
        return {k:round(v,2) if math.isfinite(v) else None for k,v in vals.items()}
    raise ValueError("FFmpeg не вернул измерение LUFS")

def gain_for(measurement,target):
    if str(target) not in TARGETS or str(target)=="off":raise ValueError("Неизвестная цель громкости")
    i=measurement.get("integrated_lufs");peak=measurement.get("true_peak_dbtp")
    if i is None or peak is None or not all(math.isfinite(x) for x in (i,peak)):
        return {"gain_db":0.,"reason":"silence_or_short"}
    # Do not amplify digital silence or very quiet background noise.
    desired=float(target)-i
    if i<-55 and desired>0:desired=0
    gain=min(desired,MAX_BOOST,PEAK_CEILING-peak)
    reason="peak_limited" if gain<desired and peak+gain<=PEAK_CEILING+.001 else "boost_limited" if gain<desired else "target"
    if i<-55 and gain==0:reason="quiet"
    return {"gain_db":round(gain,3),"reason":reason}

def source_graph(track,mix_filter,single_filter,duration,fade_filter=""):
    """Build the exact normalized-export pre-gain chain, including time offsets."""
    prefix=mix_filter if mix_filter else f"[0:a:{track}]aresample=async=1:first_pts=0"+(","+single_filter if single_filter else "")+"[a]"
    filters=[f"apad=whole_dur={duration:.6f}",f"atrim=duration={duration:.6f}"]
    if fade_filter:filters.append(fade_filter)
    filters.append("aformat=sample_rates=48000:channel_layouts=stereo")
    return prefix+";[a]"+",".join(filters)+"[levelin]"

def measure(path,start,duration,graph=None,stop=None):
    """Measure one audio signal; supports exact filtergraph used by export."""
    from . import core
    core.check_cancel(stop)
    if not math.isfinite(start) or not math.isfinite(duration) or start<0 or duration<=0:raise ValueError("Некорректный диапазон LUFS")
    analyzer="loudnorm=I=-16:TP=-2:LRA=11:print_format=json"
    args=core.ffmpeg("-loglevel","info","-ss",str(start),"-i",path,"-filter_complex_threads","2")
    if graph:args+=["-filter_complex",graph+";[levelin]"+analyzer+"[meter]","-map","[meter]"]
    else:args+=["-map","0:a:0","-af",f"atrim=duration={duration:.6f},"+analyzer]
    args+=["-vn","-sn","-dn","-f","null","-"]
    _,stderr=core.run(args,stop,timeout=max(90,duration*5),capture_stderr=True)
    return parse_measurement(stderr)

def describe(metrics,decision,target):
    i=metrics["integrated_lufs"];p=metrics["true_peak_dbtp"]
    if i is None or p is None:return "LUFS: тишина или слишком короткий сигнал; усиление отключено"
    reasons={"target":"цель","peak_limited":"ограничение пиков","boost_limited":"ограничение усиления","quiet":"не усиливаем фоновую тишину","silence_or_short":"нет измерения"}
    return f"LUFS: {i:.1f}, пик {p:.1f} dBTP → цель {target}; усиление {decision['gain_db']:+.1f} дБ ({reasons[decision['reason']]})"
