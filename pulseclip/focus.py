"""Activity-directed horizontal panning; not player/hero tracking."""
from statistics import median
import math
WIDTH,HEIGHT=64,36
def centroid(previous,current):
    if previous is None:return .5,0
    # Ignore border HUD and favor moving pixels, rejecting near-uniform scene flashes.
    vals=[]
    for y in range(4,HEIGHT-6):
        for x in range(4,WIDTH-4):
            k=y*WIDTH+x; d=abs(previous[k]-current[k])
            vals.append((x,d))
    med=median(d for _,d in vals)
    weights=[(x,max(0,d-max(12,med+5))) for x,d in vals]
    total=sum(w for _,w in weights)
    if total<300:return .5,0
    return sum(x*w for x,w in weights)/total/(WIDTH-1),min(1,total/12000)
def path_from_frames(frames,step=1.0):
    out=[]; prev=None; center=.5
    for i,frame in enumerate(frames):
        if len(frame)!=WIDTH*HEIGHT:continue
        x,confidence=centroid(prev,frame);prev=frame
        target=x if confidence>.04 else center
        shift=max(-.12,min(.12,(target-center)*.42))
        center=max(.15,min(.85,center+shift))
        out.append((i*step,center))
    return out or [(0,.5)]
def expression(points):
    # Piecewise linear sum with bounded ramps. Sample at most 40 knots.
    pts=list(points or [(0,.5)])
    if len(pts)>40:
        stride=math.ceil(len(pts)/40); pts=pts[::stride]+([pts[-1]] if pts[-1]!=pts[::stride][-1] else [])
    parts=[f"{pts[0][1]:.5f}"]
    for (a,x),(b,y) in zip(pts,pts[1:]):
        if b>a:parts.append(f"({y-x:.5f})*clip((t-{a:.3f})/{b-a:.3f},0,1)")
    # Filter expression is quoted by caller, validated numeric input only.
    return "clip(("+"+".join(parts)+")*iw-ow/2,0,iw-ow)"

def compensated_activity(previous,current,center=.5):
    """Residual motion after small global translation; not optical flow or hero detection."""
    if previous is None:return center,0.
    if len(previous)!=WIDTH*HEIGHT or len(current)!=WIDTH*HEIGHT:raise ValueError("Неверный размер кадра")
    # Reject large uniform flashes and full-screen changes before attempting alignment.
    points=[(x,y) for y in range(5,HEIGHT-7,3) for x in range(7,WIDTH-7,3)]
    deltas=[int(current[y*WIDTH+x])-int(previous[y*WIDTH+x]) for x,y in points]
    if abs(median(deltas))>40 or sum(abs(d)>38 for d in deltas)>.82*len(deltas):return center,0.
    def cost(dx,dy):
        return sum(min(48,abs(current[y*WIDTH+x]-previous[(y-dy)*WIDTH+x-dx])) for x,y in points)
    zero=cost(0,0);best=(zero,0,0)
    if zero>len(points)*3:
        for dy in range(-2,3):
            for dx in range(-3,4):
                if not dx and not dy:continue
                value=cost(dx,dy)+len(points)*.45*(abs(dx)+abs(dy))
                if value<best[0]:best=(value,dx,dy)
    dx,dy=(best[1],best[2]) if best[0]<zero*.78 else (0,0)
    residual=[]
    for y in range(5,HEIGHT-7):
        for x in range(7,WIDTH-7):
            residual.append((x,abs(current[y*WIDTH+x]-previous[(y-dy)*WIDTH+x-dx])))
    med=median(d for _,d in residual)
    if med>32 or sum(d>32 for _,d in residual)>.72*len(residual):return center,0.
    histogram=[0.]*WIDTH
    threshold=max(13,med+7)
    for x,d in residual:histogram[x]+=max(0,d-threshold)
    total=sum(histogram)
    if total<300:return center,0.
    # Choose the localized cluster, with mild preference for the current region.
    radius=8
    def utility(i):
        return sum(histogram[max(0,i-radius):min(WIDTH,i+radius+1)])/(1+.40*abs(i/(WIDTH-1)-center))
    peak=max(range(7,WIDTH-7),key=utility)
    lo,hi=max(0,peak-radius),min(WIDTH,peak+radius+1)
    mass=sum(histogram[lo:hi]);confidence=min(1.,mass/6500)*min(1.,mass/total*1.6)
    if mass<=0 or confidence<.045:return center,0.
    x=sum(i*histogram[i] for i in range(lo,hi))/mass/(WIDTH-1)
    return x,confidence

def smart_path(frames,step=.5):
    """Stable horizontal auto-pan with brief look-ahead and bounded velocity."""
    samples=[];previous=None;center=.5
    for frame in frames:
        if len(frame)!=WIDTH*HEIGHT:continue
        x,confidence=compensated_activity(previous,frame,center)
        previous=frame
        if confidence>=.07:center=x
        samples.append((x,confidence))
    if not samples:return [(0,.5)]
    # Pick a reliable initial observation so the first frame does not pan from center.
    initial=next((x for x,c in samples[:max(2,round(1.5/step)+1)] if c>=.07),.5)
    position=max(.12,min(.88,initial));out=[]
    for i,(x,c) in enumerate(samples):
        ahead=samples[min(len(samples)-1,i+1)]
        if ahead[1]>=.12 and (c<.07 or abs(ahead[0]-x)<.20):x,c=ahead
        if c>=.07 and abs(x-position)>.035:
            move=max(-.17*step,min(.17*step,(x-position)*.42))
            position=max(.12,min(.88,position+move))
        out.append((i*step,position))
    return out
