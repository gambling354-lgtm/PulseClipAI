"""Reproducible 2-hour feature-only stress test; deliberately artificial data."""
from random import Random
from time import perf_counter
from pulseclip import episodes

def main():
    rng=Random(620);n=7200
    game=[rng.uniform(0,.13) for _ in range(n)]
    motion=[rng.uniform(0,.13) for _ in range(n)]
    truths=[]
    for i,start in enumerate(range(150,7100,250)):
        length=8+(i%5)*12
        end=start+length
        focus=max(start,end-9)
        for t in range(start,end):
            game[t]=rng.uniform(.43,.58)
            motion[t]=rng.uniform(.43,.58)
        for t in range(focus,end):
            game[t]=motion[t]=.89
        if length>20:
            for t in range(start+5,start+8):game[t]=motion[t]=.05
        truths.append((start,end,focus))
        game[start-50]=motion[start-50]=1
        for t in range(end+30,end+40):game[t]=.95
    begin=perf_counter();hits=episodes.combat(game,motion,n,target=12);elapsed=perf_counter()-begin
    print(f"Represented duration: {n} s. Feature-only processing: {elapsed:.4f} s.")
    assert len(hits)==len(truths),(len(hits),len(truths))
    for (a,b,f),h in zip(truths,hits):
        assert (h["start"],h["end"])==(a,b),((a,b),h)
        assert f<=h["time"]<b,(f,h)
        assert h["focus_end"]-h["focus_start"]<=9
    print(f"{len(truths)}/{len(truths)} planted spans and high-activity focus anchors matched exactly.")
    print("Artificial spikes, audio-only blocks, and 3-second gaps did not create extra joint episodes.")
    print("Not a benchmark of full video decoding or Dota 2 accuracy.")
if __name__=="__main__":main()
