"""Synthetic 65-minute MKV benchmark; FFmpeg extraction only, not AST inference."""
import tempfile,time,wave
from pathlib import Path
from pulseclip import core,neural_audio as n

def main():
    duration=3900
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); src=root/"synthetic.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i",f"color=s=160x90:r=1:d={duration}",
            "-f","lavfi","-i",f"anullsrc=r=16000:cl=mono:d={duration}",
            "-map","0:v","-map","1:a","-c:v","libx264","-preset","ultrafast","-threads",2,
            "-c:a","pcm_s16le",src),None,timeout=180)
        media=core.probe(src)
        centers=n.choose([{"time":float(t),"strength":.7} for t in range(25,duration,50)],duration,n.window_budget(duration))
        old=root/"old";new=root/"new";old.mkdir();new.mkdir()
        t0=time.perf_counter()
        for i,t in enumerate(centers):
            a,b=n.window_bounds(t,duration)
            core.run(core.ffmpeg("-y","-ss",a,"-i",src,"-t",b-a,"-map","0:a:0","-vn","-ac",1,"-ar",16000,"-c:a","pcm_s16le",old/f"{i}.wav"),None,timeout=45)
        per_seek=time.perf_counter()-t0
        t0=time.perf_counter()
        result=n.extract_windows(media,0,centers,new,None,lambda p:None)
        one_pass=time.perf_counter()-t0
        for i,item in enumerate(result):
            with wave.open(str(old/f"{i}.wav"),"rb") as a,wave.open(item["path"],"rb") as b:
                assert a.readframes(a.getnframes())==b.readframes(b.getnframes())
        print(f"{duration/60:.0f} min synthetic MKV; {len(centers)} equal PCM windows")
        print(f"Individual FFmpeg launches: {len(centers)}, time {per_seek:.2f}s")
        print(f"One aligned FFmpeg pass: 1, time {one_pass:.2f}s")
        print("Extraction-only synthetic result, not production hardware or model inference.")
if __name__=="__main__":main()
