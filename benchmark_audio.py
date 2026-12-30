"""Measure actual audio feature extraction on a supplied file or 10-minute synthetic MKV."""
from __future__ import annotations
import argparse, tempfile, time
from pathlib import Path
from pulseclip import core, audioscan, trackroles
from pulseclip.cache import FeatureCache

def create(path):
    duration=600
    g="0.015*sin(2*PI*440*t)+0.25*sin(2*PI*440*t)*between(mod(t,60),10,14)"
    m="0.01*sin(2*PI*880*t)+0.30*sin(2*PI*880*t)*between(mod(t,60),35,38)"
    core.run(core.ffmpeg("-f","lavfi","-i",f"color=size=320x180:rate=10:duration={duration}","-f","lavfi","-i",f"aevalsrc='{g}':s=48000:d={duration}","-f","lavfi","-i",f"aevalsrc='{m}':s=48000:d={duration}","-map","0:v","-map","1:a","-map","2:a","-metadata:s:a:0","title=Game","-metadata:s:a:1","title=Mic","-c:v","libx264","-preset","ultrafast","-threads","2","-c:a","aac",path),timeout=120)
def main():
    p=argparse.ArgumentParser();p.add_argument("video",nargs="?",type=Path);a=p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);src=a.video or root/"synthetic.mkv"
        if not a.video:create(src)
        m=core.probe(src);r=trackroles.suggest(m.audio);g,mic=r["game"],r["mic"]
        if g is None or mic is None:raise ValueError("Two separate tracks required")
        start=time.perf_counter();old=[core.audio_levels(m,g),core.audio_levels(m,mic),core.mic_envelope(m,mic)];old_time=time.perf_counter()-start
        start=time.perf_counter();data,env=audioscan.scan(m,[g,mic],mic);new_time=time.perf_counter()-start
        cache=FeatureCache(root/"cache",src);audioscan.cached_scan(m,[g,mic],mic,cache)
        start=time.perf_counter();c=audioscan.cached_scan(m,[g,mic],mic,cache);cache_time=time.perf_counter()-start
        assert c==(data,env)
        errors=[]
        for x,y in zip(old,[data[g],data[mic],env]):
            errors.append(max(abs(v-w) for v,w in zip(x,y)))
        print(f"Source: {m.duration:.2f} s, {m.width}x{m.height}, {m.fps:.2f} FPS, {len(m.audio)} audio tracks")
        print(f"Separate passes: {old_time:.3f} s; one pass: {new_time:.3f} s; cached: {cache_time:.4f} s")
        print(f"Measured speed ratio: {old_time/new_time:.2f}x")
        print("Maximum level differences (dB, overlapping intervals):", [round(x,3) for x in errors])
        print("New level counts:",len(data[g]),len(data[mic]),len(env))
        print("This measures audio features only, not video, speech or render performance.")
        if not a.video:print("Synthetic 10-minute low-bitrate video with continuous 48 kHz AAC tracks. Not the user's PC or OBS 1080p60 match.")
if __name__=="__main__":main()
