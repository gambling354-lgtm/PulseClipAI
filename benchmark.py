"""Reproducible local synthetic benchmark; no third-party game assets."""
import tempfile,time,platform
from pathlib import Path
from pulseclip import core, evaluation
from pulseclip.cache import FeatureCache
def main():
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/"benchmark.mkv"
        duration=60
        args=core.ffmpeg("-y","-f","lavfi","-i",f"color=c=0x171322:s=1920x1080:r=60:d={duration}",
            "-f","lavfi","-i",f"aevalsrc=0.01*sin(2*PI*440*t)+0.4*sin(2*PI*440*t)*between(t\\,12\\,16):s=48000:d={duration}",
            "-f","lavfi","-i",f"aevalsrc=0.01*sin(2*PI*880*t)+0.5*sin(2*PI*880*t)*between(t\\,39\\,43):s=48000:d={duration}",
            "-filter_complex","[0:v]drawbox=x=400:y=200:w=800:h=500:color=0x9b6aff:t=fill:enable='between(t,12,16)',drawbox=x=800:y=300:w=600:h=400:color=0x805ac0:t=fill:enable='between(t,39,43)'[v];[1:a]asplit=2[g1][g2];[2:a]asplit=2[m1][m2];[g1][m1]amix=inputs=2:normalize=1[mix]",
            "-map","[v]","-map","[mix]","-map","[g2]","-map","[m2]","-c:v","libx264","-preset","ultrafast","-threads","4","-c:a","aac",path)
        start=time.perf_counter();core.run(args);generated=time.perf_counter()-start
        m=core.probe(path);cache=FeatureCache(Path(d)/"cache",path)
        print(f"Host: {platform.system()} {platform.machine()}, Python {platform.python_version()}")
        print(f"Synthetic source: {m.width}x{m.height}, 60 fps, {m.duration:.2f} seconds, {len(m.audio)} audio tracks")
        print(f"Generate: {generated:.2f}s; source bytes: {path.stat().st_size}")
        times=[]
        for i in range(2):
            start=time.perf_counter();clips=core.analyze(m,1,2,count=4,length=12,cache=cache,log=print)
            times.append(time.perf_counter()-start);print(f"Analysis run {i+1}: {times[-1]:.3f}s, {len(clips)} clips")
        assert any(c.start<14<c.end for c in clips) and any(c.start<41<c.end for c in clips)
        truth=[{"time":14,"label":"Artificial action"},{"time":41,"label":"Artificial reaction"}]
        for mode in ("smart","legacy"):
            start=time.perf_counter();comparison=core.analyze(m,1,2,count=4,length=12,cache=cache,ranker=mode)
            report=evaluation.evaluate(comparison,truth)
            print(f"{mode}: {len(comparison)} clips, F1={report['f1']:.2f}, coverage={report['coverage']:.2f}, cached analysis={time.perf_counter()-start:.4f}s (synthetic)")

        print(f"Cache speed ratio: {times[0]/max(.001,times[1]):.1f}x (this synthetic workload only)")
        clip=clips[0];target=Path(d)/"export.mp4";start=time.perf_counter()
        encoder=core.export(m,clip.start,min(clip.end,clip.start+3),target,"fit",0,True,fps=60,quality="fast",log=lambda s:print(s.splitlines()[0]))
        v=core.probe(target);print(f"Export 3 seconds: {time.perf_counter()-start:.2f}s, {v.width}x{v.height}, {encoder}")
        assert (v.width,v.height)==(1080,1920)
        print("PASS: known synthetic events detected; export decoded; no performance claim for user PC.")
if __name__=="__main__":main()
