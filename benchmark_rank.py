"""Reproducible synthetic feature benchmark and exact candidate-selection comparison.
This is NOT a benchmark of full Dota video analysis or measured real-match accuracy.
"""
import array,random,time,math,platform
from unittest.mock import patch
from pulseclip import features,selection,core,evaluation
def main():
    rng=random.Random(44)
    frames=[rng.randbytes(64*36) for _ in range(1201)]
    samples=[array.array("h",(rng.randint(-30000,30000) for _ in range(8000))) for _ in range(120)]
    def calculate():
        return ([features.frame_change(a,b) for a,b in zip(frames,frames[1:])],[features.audio_db(x) for x in samples])
    start=time.perf_counter();fast=calculate();fast_s=time.perf_counter()-start
    with patch.object(features,"_np",None):
        start=time.perf_counter();slow=calculate();slow_s=time.perf_counter()-start
    difference=max(abs(a-b) for x,y in zip(fast,slow) for a,b in zip(x,y))
    assert difference<1e-8
    print(f"Host: {platform.system()}, optional NumPy: {features._np is not None}")
    print(f"1200 frame differences (10 min at 2 Hz), 120 one-second PCM blocks: {fast_s:.4f}s accelerated/available path vs {slow_s:.4f}s stdlib, max error {difference:.3g}")
    # High-scoring wide candidate overlaps two narrower valid events. Exact optimization
    # should find both higher combined utility candidates. This is a contrived regression.
    clips=[core.Clip(0,20,95,[],anchor=10),core.Clip(0,8,65,[],anchor=4),core.Clip(12,20,65,[],anchor=16)]
    truth=[{"time":4,"label":"A"},{"time":16,"label":"B"}]
    for mode in ("legacy","smart"):
        idx,_=selection.choose(clips,2,0,mode)
        result=evaluation.evaluate([clips[i] for i in idx],truth)
        print(f"{mode}: selected={idx}, score_sum={sum(clips[i].score for i in idx)}, F1={result['f1']:.2f}, coverage={result['coverage']:.2f}")
    print("Synthetic designed cases only. Not a real-match quality or overall performance claim.")
if __name__=="__main__":main()
