"""Synthetic 65-min GSI journal benchmark; does not run Dota, OBS or video decoding."""
import time, tracemalloc
from pulseclip.gsi import Snapshot,summarize,PLAY,PRE,POST

def main():
    length=65*60; kill_times=list(range(90,length-30,120));samples=[];kills=0
    for i in range(length*4):
        t=i/4
        if t in kill_times:kills+=1
        samples.append(Snapshot(100+t,'4321',PRE if i==0 else POST if i==length*4-1 else PLAY,t-1,kills,0,0,100,True,74))
    anchors=[(100+i/2,i/2) for i in range(2*length+1)]
    tracemalloc.start();a=time.perf_counter();r=summarize(samples,anchors);elapsed=time.perf_counter()-a;_,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    assert r['complete'] and len(r['events'])==len(kill_times)
    assert all(abs(row['time']-t)<.01 for row,t in zip(r['events'],kill_times))
    print(f'65 min, {len(samples)} GSI samples, {len(anchors)} OBS anchors, {len(r["events"])} kills: {elapsed:.3f}s, {peak/1024/1024:.2f} MiB temporary allocations; exact synthetic timestamp matches')
if __name__=='__main__':main()
