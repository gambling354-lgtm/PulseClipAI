"""Robust lightweight signal features for long recordings, with optional NumPy."""
import math
try:
    import numpy as _np
except ImportError:
    _np=None

def audio_db(samples):
    if not len(samples):return -90.
    if _np is not None:
        a=_np.asarray(samples,dtype=_np.float64)
        rms=float(_np.sqrt(_np.mean(a*a)))
        whole=len(a)//1000;peak=0.
        if whole:
            blocks=a[:whole*1000].reshape(-1,1000)
            peak=float(_np.sqrt(_np.mean(blocks*blocks,axis=1)).max())
        tail=a[whole*1000:]
        if len(tail):peak=max(peak,float(_np.sqrt(_np.mean(tail*tail))))
    else:
        rms=math.sqrt(sum(v*v for v in samples)/len(samples))
        blocks=[]
        for i in range(0,len(samples),1000):
            a=samples[i:i+1000]
            if len(a):blocks.append(math.sqrt(sum(v*v for v in a)/len(a)))
        peak=max(blocks,default=rms)
    return 20*math.log10(max(1,.72*rms+.28*peak)/32768)

def frame_change(prev,cur,w=64,h=36):
    if prev is None:return 0.
    if len(prev)!=w*h or len(cur)!=w*h:raise ValueError("Неверный размер кадра анализа")
    if _np is not None:
        def arr(x):
            if isinstance(x,(bytes,bytearray,memoryview)):return _np.frombuffer(x,dtype=_np.uint8).astype(_np.int16)
            return _np.asarray(x,dtype=_np.int16)
        vals=_np.abs(arr(prev)-arr(cur)).reshape(h,w)
        interior=vals[3:h-6,4:w-4]
        overall=float(vals.mean());inner=float(interior.mean()) if interior.size else overall
        spread=float(_np.count_nonzero(vals>30)/vals.size)
    else:
        values=[];interior=[]
        for y in range(h):
            for x in range(w):
                i=y*w+x;d=abs(int(prev[i])-int(cur[i]));values.append(d)
                if 4<=x<w-4 and 3<=y<h-6:interior.append(d)
        overall=sum(values)/len(values)
        inner=sum(interior)/len(interior) if interior else overall
        spread=sum(d>30 for d in values)/len(values)
    score=.25*overall+.75*inner
    if spread>.82 and overall>50:score*=.42
    return score
