"""Synthetic 2K processing benchmark; not a measurement of user's GPU."""
import time,statistics
from pulseclip import core
OLD="[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920:x='(iw-ow)/2':y='(ih-oh)/2',setsar=1,fps=60[v]"
NEW=core.filter_video("crop",60)
def bench(graph):
    t=time.perf_counter()
    core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=2560x1440:rate=60:duration=2","-filter_complex_threads","2","-filter_complex",graph,"-map","[v]","-an","-f","null","-"),timeout=90)
    return time.perf_counter()-t
if __name__=="__main__":
    old=[];new=[]
    for i in range(3):
        if i%2: new.append(bench(NEW));old.append(bench(OLD))
        else: old.append(bench(OLD));new.append(bench(NEW))
    print("Synthetic 2560x1440 60 FPS, 2 s clips, CPU filter only, 3 runs each")
    print("Old full-scale first:",[round(x,3) for x in old],"median",round(statistics.median(old),3))
    print("New crop-first:",[round(x,3) for x in new],"median",round(statistics.median(new),3))
    print("Speed ratio:",round(statistics.median(old)/statistics.median(new),2))
