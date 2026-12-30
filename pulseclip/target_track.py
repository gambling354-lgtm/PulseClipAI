"""Appearance tracking of a user-selected patch, not automatic hero identification."""
import numpy as np
from . import core, framing
W,H=192,108
R=5
def path(frames,point,step=.5):
    x,y=framing.position(point)
    cx=int(np.clip(round(x*(W-1)),R,W-R-1));cy=int(np.clip(round(y*(H-1)),R,H-R-1))
    out=[];template=None;found=0;total=0;confidence=0
    for i,raw in enumerate(frames):
        if len(raw)!=W*H*3:continue
        frame=np.frombuffer(raw,dtype=np.uint8).reshape(H,W,3).astype(np.float32)
        total+=1
        if template is None:
            patch=frame[cy-R:cy+R+1,cx-R:cx+R+1].copy()
            if patch.std()<10:raise ValueError("Объект слишком однотонный. Выберите более контрастную область.")
            template=patch
            confidence=1.;found+=1
        else:
            # Search only a bounded neighborhood. Cosine similarity on normalized color patch.
            x0=max(R,cx-18);x1=min(W-R-1,cx+18);y0=max(R,cy-13);y1=min(H-R-1,cy+13)
            area=frame[y0-R:y1+R+1,x0-R:x1+R+1]
            windows=np.lib.stride_tricks.sliding_window_view(area,(2*R+1,2*R+1),axis=(0,1))
            candidates=windows.transpose(0,1,3,4,2).reshape(y1-y0+1,x1-x0+1,-1)
            t=template.ravel();t=t-t.mean();z=candidates-candidates.mean(axis=-1,keepdims=True)
            similarity=np.sum(z*t,axis=-1)/(np.sqrt(np.sum(z*z,axis=-1))*np.linalg.norm(t)+1e-6)
            # Favor continuity, prevent jumps to unrelated patches.
            yy,xx=np.indices(similarity.shape);utility=similarity-.002*(abs(xx+x0-cx)+abs(yy+y0-cy))
            iy,ix=np.unravel_index(utility.argmax(),utility.shape);confidence=float(similarity[iy,ix])
            if confidence>=.72:
                cx=x0+int(ix);cy=y0+int(iy);found+=1
                if confidence>.9:template=.96*template+.04*frame[cy-R:cy+R+1,cx-R:cx+R+1]
        previous=out[-1][1] if out else cx/(W-1)
        pos=previous+max(-.14,min(.14,(cx/(W-1)-previous)*.7))
        out.append((i*step,float(pos)))
    if not out:raise core.MediaError("Нет кадров для слежения")
    return out,found/max(1,total)
def scan(m,a,b,point,stop):
    args=core.ffmpeg("-ss",a,"-i",m.path,"-t",b-a,"-an","-vf",f"fps=2,scale={W}:{H},format=rgb24","-f","rawvideo","pipe:1")
    return path(core.pipe_blocks(args,W*H*3,stop),point)
