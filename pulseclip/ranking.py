"""Pure, deterministic ranking of candidate windows, independent of FFmpeg."""
from statistics import median
import math, re
from . import reactions
PROFILES = {
    "balanced": (.40,.32,.28),
    "action": (.49,.12,.39),
    "reaction": (.22,.62,.16),
    # Dota-oriented high-recall mode: prioritize game audio and visual activity,
    # while retaining microphone as a secondary cue. Scores remain heuristics.
    "dota": (.46,.10,.44),
}
REACTION = re.compile(r"ахах|ха-ха|лол|жесть|офигеть|капец|laugh|oh my god|не может быть|что это было|вот это",re.I)
def smooth(values, radius=2):
    if not values: return []
    return [sum(values[max(0,i-radius):i+radius+1])/len(values[max(0,i-radius):i+radius+1]) for i in range(len(values))]
def evidence(game,mic,motion,n,profile,preferences=None):
    weights=PROFILES[profile]
    if preferences and profile=="balanced": weights=tuple(w*f for w,f in zip(weights,preferences))
    active=[bool(game),bool(mic),bool(motion)]
    total=sum(w for w,a in zip(weights,active) if a) or 1
    def at(arr,i): return arr[i] if i<len(arr) else 0
    base=[]
    for i in range(n):
        vals=tuple(at(a,i) for a in (game,mic,motion))
        base.append(sum(v*w for v,w in zip(vals,weights))/total)
    trend=smooth(base)
    # A burst backed by nearby activity outranks an isolated noisy sample.
    return [(min(1,.68*v+.32*trend[i]),i,at(game,i),at(mic,i),at(motion,i)) for i,v in enumerate(base)]
def candidate_peaks(rows,length,count,threshold=.07):
    peaks=[]
    for row in sorted(rows,key=lambda x:(-x[0],x[1])):
        if row[0]<threshold: break
        if all(abs(row[1]-p[1])>=max(4,length*.45) for p in peaks): peaks.append(row)
        if len(peaks)>=min(45,max(count*4,12)): break
    return peaks
def choose_bounds(t,target,duration,rows,adaptive,max_clip=0):
    target=min(target,duration,max_clip if max_clip else duration)
    start=max(0,min(t-target*.42,duration-target)); end=start+target
    if adaptive and rows:
        # Keep lead-in, allow a little extra time for the end of the action.
        active=[i for i in range(max(0,int(t-target*.45)),min(len(rows),int(t+target*.65)+1)) if rows[i][0]>=.20]
        if active:
            start=min(start,max(0,active[0]-3)); end=max(end,min(duration,active[-1]+4))
        maxlen=min(duration,target*1.35,max_clip if max_clip else duration)
        if end-start>maxlen: end=min(duration,start+maxlen)
    return round(start,2),round(end,2)
def category(g,m,v,events,transcript):
    if events: return "Событие Dota"
    if reactions.classify(transcript): return "Реакция / юмор?"
    if m>=.5 and m>g*1.1 and m>=v*.85: return "Реакция"
    if g>=.35 or v>=.35: return "Экшен"
    return "Активность"

def learned_weights(ratings):
    """Bounded, opt-in personal preference adjustment from explicit ratings."""
    good=[s for r,s in ratings if r==1 and len(s)==3]
    bad=[s for r,s in ratings if r==-1 and len(s)==3]
    if len(good)<2 or len(bad)<2:return (1.,1.,1.)
    confidence=min(1.,(len(good)+len(bad))/20)
    diffs=[sum(s[i] for s in good)/len(good)-sum(s[i] for s in bad)/len(bad) for i in range(3)]
    return tuple(round(max(.7,min(1.3,1+.5*confidence*d)),4) for d in diffs)
