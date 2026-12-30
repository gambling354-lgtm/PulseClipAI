"""Reproducible synthetic feature benchmark; excludes FFmpeg and real footage."""
import time,statistics
from pulseclip import motionguard,core
if not motionguard.available():raise SystemExit("Install NumPy first")
import numpy as np
rng=np.random.default_rng(42)
texture=rng.integers(30,180,(36,64),dtype=np.uint8)
frames=[]
for i in range(1200):
    frame=np.roll(texture,2*i if i<800 else 1600,axis=1).copy()
    if 900<=i<960:frame[12:24,23:41]=240 if i%2 else 20
    frames.append(frame.tobytes())
start=time.perf_counter();pairs=[];prev=None
for frame in frames:
    pairs.append(motionguard.measure(prev,frame));prev=frame
elapsed=time.perf_counter()-start
rows=[motionguard.aggregate(pairs[i:i+2]) for i in range(0,len(pairs),2)]
raw=core.normalize([r["raw"] for r in rows],8);fixed=motionguard.correct(rows)
print(f"Frames: {len(frames)}; {elapsed:.3f}s for feature computation only ({len(frames)/elapsed:.1f} frames/s)")
print(f"Pan seconds: {sum(r['camera'] for r in rows[:400])}/400; raw median {statistics.median(raw[:400]):.4f}; residual median {statistics.median(fixed[:400]):.4f}")
print(f"Local movement seconds 450–479: max raw={max(raw[450:480]):.4f}; max corrected={max(fixed[450:480]):.4f}")
print("Synthetic 64x36 feature benchmark; no real-game precision or video decoding speed measured.")
assert max(fixed[450:480])>.1
assert statistics.median(fixed[:400])<.12
