"""Conservative waveform-copy suppression for analysis only (not audio repair).
A similar amplitude envelope alone does not establish duplicate audio.
"""
from __future__ import annotations
import math
try:
    import numpy as np
except ImportError:
    np=None

MAX_DELAY=.12
MIN_CORR=.90
def available():return np is not None

def measure(context,mic,rate=8000):
    """Match the current mic block against a padded game block +/- 120 ms.
    Only a very high signed or inverted waveform correlation qualifies.
    Unrelated/quiet signals remain unchanged. Preserve measured residual.
    """
    if np is None:return mic,0.,0
    lag=round(rate*MAX_DELAY)
    y=np.asarray(mic,dtype=np.float64);x=np.asarray(context,dtype=np.float64)
    n=len(y)
    if n<rate//4 or len(x)!=n+2*lag:return mic,0.,0
    yc=y-y.mean();ey=float(np.dot(yc,yc))
    if ey/n<64**2:return mic,0.,0
    fft_size=1<<(len(x)+n-2).bit_length()
    dot=np.fft.irfft(np.fft.rfft(x,fft_size)*np.conj(np.fft.rfft(yc,fft_size)),fft_size)[:2*lag+1]
    sums=np.r_[0.,np.cumsum(x)];squares=np.r_[0.,np.cumsum(x*x)]
    means=(sums[n:]-sums[:-n])/n
    ex=np.maximum(0,squares[n:]-squares[:-n]-n*means*means)
    valid=ex/n>=64**2
    r=np.divide(dot,np.sqrt(np.maximum(1,ex*ey)),out=np.zeros_like(dot),where=valid)
    best=int(np.argmax(np.abs(r)));corr=min(1.,abs(float(r[best])))
    if corr<MIN_CORR:return mic,0.,0
    # Pure tones/repetitive signals can have many indistinguishable delays.
    # Require a sufficiently distinct correlation peak to avoid guessing.
    exclusion=max(4,rate//250)
    other=max(float(np.max(np.abs(r[:max(0,best-exclusion)]),initial=0)),
              float(np.max(np.abs(r[min(len(r),best+exclusion+1):]),initial=0)))
    if other>corr-.025:return mic,0.,0
    aligned=x[best:best+n]-means[best]
    gain=float(dot[best]/ex[best])
    # Residual preserves independent voice/noise; never alter the source waveform.
    residual=np.rint(np.clip(y-gain*aligned,-32768,32767)).astype(np.int16)
    return residual,corr,lag-best

class Stream:
    """One block lookahead, bounded PCM memory. Returns time-aligned feature inputs."""
    def __init__(self,rate=8000):
        self.rate=rate;self.lag=round(rate*MAX_DELAY);self.previous=None;self.pending=None
    def push(self,game,mic):
        result=None
        if self.pending is not None:
            pg,pm=self.pending
            left=self.previous[-self.lag:] if self.previous is not None else []
            right=game[:self.lag]
            context=[0]*(self.lag-len(left))+list(left)+list(pg)+list(right)+[0]*(self.lag-len(right))
            clean,corr,delay=measure(context,pm,self.rate)
            result=(clean,corr,delay)
            self.previous=pg
        self.pending=(game,mic)
        return result
    def finish(self):
        if self.pending is None:return None
        result=self.push([],[]);self.pending=None
        return result
