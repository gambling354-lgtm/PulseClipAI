"""Small pure helpers for a non-destructive clip review UI."""
from copy import deepcopy
FILTERS=("Все","Избранные","Без оценки","Одобренные","Отклонённые","Игровые события","Реакции","Звуковые совпадения","Игровые эпизоды","Эпизод + реакция")
def visible(clips,mode="Все",order="Балл"):
    rows=[]
    for i,c in enumerate(clips):
        if mode=="Избранные" and not c.favorite:continue
        if mode=="Без оценки" and c.rating!=0:continue
        if mode=="Одобренные" and c.rating!=1:continue
        if mode=="Отклонённые" and c.rating!=-1:continue
        if mode=="Игровые события" and c.category not in ("Событие Dota","Событие матча") and not any(r.startswith("OCR:") for r in c.reasons):continue
        if mode=="Игровые эпизоды" and not any(r.startswith("Эпизод:") for r in c.reasons):continue
        if mode=="Эпизод + реакция" and not c.score_details.get("nearby_mic_reaction",False):continue
        if mode=="Реакции" and not c.category.startswith("Реакция") and not any(r.startswith(("Речь:","Микрофон:")) for r in c.reasons):continue
        if mode=="Звуковые совпадения" and c.category!="Звуковое совпадение" and not any(r.startswith("Похожий звук:") for r in c.reasons):continue
        rows.append((i,c))
    return sorted(rows,key=(lambda pair:(pair[1].start,pair[0])) if order=="Время" else (lambda pair:(-pair[1].score,pair[1].start,pair[0])))
def envelope(values,width):
    """Max per screen pixel; preserves short activity spikes on long timelines."""
    if not values or width<=0:return []
    n=len(values)
    if n<=width:return [(round(i*width/max(1,n)),max(0,min(1,float(v)))) for i,v in enumerate(values)]
    out=[]
    for x in range(width):
        a=x*n//width;b=(x+1)*n//width
        out.append((x,max(0,min(1,max(values[a:max(a+1,b)])))))
    return out
class UndoStack:
    def __init__(self,maxlen=20):self.maxlen=maxlen;self.items=[];self.future=[]
    def push(self,clips):
        self.items.append(deepcopy(clips));self.items=self.items[-self.maxlen:];self.future.clear()
    def undo(self,current=None):
        if not self.items:return None
        if current is not None:self.future.append(deepcopy(current))
        return self.items.pop()
    def redo(self,current):
        if not self.future:return None
        self.items.append(deepcopy(current));self.items=self.items[-self.maxlen:]
        return self.future.pop()
    def clear(self):self.items.clear();self.future.clear()

def available_speech(trace,clips,start,end):
    """Reuse only existing automatic speech; never infer or copy user-edited captions."""
    pool=trace.get("speech",[]) or [r for c in clips if not c.captions_edited for r in c.segments]
    found={}
    for r in pool:
        if r["end"]>start and r["start"]<end:
            key=(r["start"],r["end"],r["text"])
            if key not in found or len(r.get("words",[]))>len(found[key].get("words",[])):found[key]=r
    return sorted(found.values(),key=lambda x:(x["start"],x["end"],x["text"]))

def montage_plan(clips,budget=0,order="chronological"):
    """Exact non-overlapping interval selection under a conservative duration budget.
    Whole clips, no hidden trims. Favorite/positive ratings increase the utility.
    """
    import math
    from array import array
    from bisect import bisect_right
    clips=list(clips)
    if len(clips)>100:raise ValueError("Для общего ролика выберите не более 100 кандидатов")
    if not math.isfinite(budget) or not 0<=budget<=3600:raise ValueError("Лимит монтажа: 0–3600 секунд")
    if order not in ("chronological","hook"):raise ValueError("Неизвестный порядок монтажа")
    for c in clips:
        if not math.isfinite(c.start) or not math.isfinite(c.end) or not 0<=c.start<c.end:raise ValueError("Некорректные границы монтажа")
    indices=sorted(range(len(clips)),key=lambda i:(clips[i].end,clips[i].start,i))
    ends=[clips[i].end for i in indices]
    pred=[bisect_right(ends,clips[i].start+1e-8,0,j) for j,i in enumerate(indices)]
    values=[max(1,min(100,int(clips[i].score)))+30*int(clips[i].favorite)+15*int(clips[i].rating==1) for i in indices]
    costs=[max(1,math.ceil((clips[i].end-clips[i].start)*10-1e-8)) for i in indices]
    chosen=[];n=len(indices)
    if not budget:
        dp=[0]*(n+1)
        for j in range(1,n+1):dp[j]=max(dp[j-1],dp[pred[j-1]]+values[j-1])
        j=n
        while j:
            if dp[j]==dp[j-1]:j-=1;continue
            chosen.append(indices[j-1]);j=pred[j-1]
    else:
        cap=min(int(budget*10+1e-8),sum(costs))
        dp=[array("i",[0])*(cap+1)]
        for j in range(1,n+1):
            row=array("i",dp[j-1]);prev=dp[pred[j-1]];cost=costs[j-1];value=values[j-1]
            for k in range(cost,cap+1):
                row[k]=max(row[k],prev[k-cost]+value)
            dp.append(row)
        j=n;k=cap
        while j:
            if dp[j][k]==dp[j-1][k]:j-=1;continue
            chosen.append(indices[j-1]);k-=costs[j-1];j=pred[j-1]
    chosen.sort(key=lambda i:(clips[i].start,i))
    if order=="hook" and chosen:
        # Put the highest utility clip first, then preserve order of remaining clips.
        first=max(chosen,key=lambda i:(max(1,min(100,int(clips[i].score)))+30*int(clips[i].favorite)+15*int(clips[i].rating==1),-clips[i].start))
        chosen.remove(first);chosen.insert(0,first)
    positions={i:j+1 for j,i in enumerate(chosen)}
    decisions=[]
    for i,c in enumerate(clips):
        if i in positions:reason="Включён"
        elif budget and c.end-c.start>budget+1e-8:reason="Длиннее бюджета"
        elif any(min(c.end,clips[j].end)-max(c.start,clips[j].start)>1e-8 for j in chosen):reason="Пересекается с включённым"
        else:reason="Не вошёл в оптимальный набор"
        decisions.append({"index":i,"position":positions.get(i),"reason":reason})
    return {"selected":chosen,"duration":sum(clips[i].end-clips[i].start for i in chosen),"budget":budget,"order":order,"decisions":decisions}

def montage_selection(clips,budget=0,order="chronological"):
    clips=list(clips)
    return [clips[i] for i in montage_plan(clips,budget,order)["selected"]]
