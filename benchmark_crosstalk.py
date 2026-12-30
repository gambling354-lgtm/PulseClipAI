"""Reproducible model-free CPU benchmark on original synthetic PCM blocks."""
import time
from pulseclip import crosstalk,features
def main():
    np=crosstalk.np
    if np is None:print("NumPy unavailable");return
    rng=np.random.default_rng(128);rate=8000
    # 60 seconds of PCM repeated ten times; no protected music or gameplay.
    g=rng.integers(-15000,15000,rate*60,dtype=np.int16)
    mic=np.r_[np.zeros(240,dtype=np.int16),g[:-240]//2]
    # Every other five-second interval is independent audio.
    for i in range(5,60,10):mic[i*rate:(i+5)*rate]=rng.integers(-8000,8000,5*rate,dtype=np.int16)
    t=time.perf_counter();count=0;total=0
    stream=crosstalk.Stream(rate)
    for _ in range(10):
        for i in range(60):
            result=stream.push(g[i*rate:(i+1)*rate],mic[i*rate:(i+1)*rate])
            if result is not None:
                count+=result[1]>=crosstalk.MIN_CORR;total+=1;features.audio_db(result[0])
    result=stream.finish()
    if result is not None:count+=result[1]>=crosstalk.MIN_CORR;total+=1
    elapsed=time.perf_counter()-t
    print(f"PCM duration={total}s (synthetic), qualified copy blocks={count}, measured CPU time={elapsed:.3f}s")
    print(f"PCM throughput={total/elapsed:.1f}x real time; excludes FFmpeg and other analysis; not user hardware.")
if __name__=="__main__":main()
