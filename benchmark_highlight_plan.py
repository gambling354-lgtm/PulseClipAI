"""Reproducible invariant stress test; all timelines are synthetic."""
import random
from pulseclip import playerkills as p,highlight_plan as h

def main():
    r=random.Random(12)
    total=0
    for _ in range(1000):
        duration=3900.
        ts=sorted(r.sample(range(3,3895),r.randrange(3,90)))
        rows=[p.Kill(t,r.randint(1,3),uncertainty=r.uniform(0,2)) for t in ts]
        base=p.build_clips(rows,duration)
        episodes=[]
        for _ in range(60):
            a=r.uniform(0,duration-5);b=min(duration,a+r.uniform(4,200))
            episodes.append({"start":a,"end":b,"strength":r.uniform(.45,.95),
                "contrast":r.uniform(.01,.5),"active_seconds":(b-a)*r.uniform(.3,.9)})
        out=h.refine_kills(base,episodes,duration)
        assert sorted(t for c in out for t in c.score_details["times"])==ts
        assert sum(c.score_details["player_kills"] for c in out)==sum(e.count for e in rows)
        assert all(0<=c.start<c.end<=duration and
            all(c.start<=t<=c.end for t in c.score_details["times"]) and
            c.end-c.start<=120+1e-6 for c in out)
        total+=len(ts)
    print("1000 simulated 65-minute timelines,",total,"event timestamps: all preserved; no bounds violations")
if __name__=="__main__":main()
