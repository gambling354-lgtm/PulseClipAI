"""Reproducible 1-hour feature-only benchmark (no media decoding or real match)."""
import random,time
from pulseclip import episodes
def main():
    rng=random.Random(75);n=3600
    game=[rng.uniform(0,.15) for _ in range(n)]
    motion=[rng.uniform(0,.15) for _ in range(n)]
    mic=[rng.uniform(-65,-50) for _ in range(n*8)]
    fights=[120,880,1615,2790,3500]
    reactions=[350,1120,2080,3150]
    for t in fights:
        for i in range(t,t+8):game[i]=.87;motion[i]=.80
    for t in reactions:
        for i in (0,4,8):
            mic[t*8+i:t*8+i+3]=[-19.]*3
    for t in (40,500,1300,2450):
        game[t]=motion[t]=1.;mic[t*8]=-8.
    start=time.perf_counter();a=episodes.combat(game,motion,n);b=episodes.acoustic(mic,n)
    elapsed=time.perf_counter()-start
    print(f"Duration represented: {n} seconds; feature-only computation: {elapsed:.3f} s")
    print("Joint activity:",[round(x["time"],2) for x in a])
    print("Microphone bursts:",[round(x["time"],2) for x in b])
    assert len(a)==len(fights) and all(t<=h["time"]<t+8 for t,h in zip(fights,a))
    assert len(b)==len(reactions) and all(t<=h["time"]<t+2 for t,h in zip(reactions,b))
    print("All 9 planted patterns localized; isolated injected spikes ignored.")
    print("Synthetic features only; not a claim about real detection precision or GPU speed.")
if __name__=="__main__":main()
