"""Time-domain viewport for precise review of hours-long recordings."""
from __future__ import annotations
from dataclasses import dataclass
import math

ZOOMS=(1,2,5,10,20,50,100,200)

@dataclass
class View:
    duration:float
    zoom:int=1
    start:float=0.
    def __post_init__(self):
        if not math.isfinite(self.duration) or self.duration<=0:raise ValueError("Некорректная длительность")
        self.set_zoom(self.zoom,self.start,0.)
    @property
    def span(self):return min(self.duration,max(4.,self.duration/self.zoom))
    @property
    def end(self):return self.start+self.span
    def pan(self,start):
        if not math.isfinite(start):raise ValueError("Некорректная позиция")
        self.start=max(0.,min(self.duration-self.span,start))
    def set_zoom(self,zoom,anchor,ratio=.5):
        if zoom not in ZOOMS or not math.isfinite(anchor) or not 0<=ratio<=1:raise ValueError("Некорректный масштаб")
        self.zoom=zoom;self.pan(anchor-self.span*ratio)
    def ensure(self,at):
        if not self.start<=at<=self.end:self.pan(at-self.span/2)
    def scroll(self,kind,value,unit=None):
        if kind=="moveto":self.pan(float(value)*self.duration)
        elif kind=="scroll" and unit in ("units","pages"):self.pan(self.start+int(value)*self.span*(.1 if unit=="units" else .85))
        else:raise ValueError("Некорректная прокрутка")
    def fractions(self):return self.start/self.duration,self.end/self.duration
    def x(self,at,width):return (at-self.start)/self.span*width
    def at(self,x,width):return min(self.duration,self.end,max(self.start,self.start+x/max(1,width)*self.span))
    def visible(self,at):return self.start<=at<=self.end
    def interval(self,a,b,width):
        a,b=max(a,self.start),min(b,self.end)
        return (self.x(a,width),self.x(b,width)) if b>a else None
    def ticks(self,width):
        desired=self.span/max(2,width/100)
        power=10**math.floor(math.log10(desired))
        step=next((x*power for x in (1,2,5,10) if x*power>=desired),10*power)
        return [(self.x(i*step,width),i*step) for i in range(math.ceil(self.start/step),math.floor(self.end/step)+1)]
    def envelope(self,values,width):
        """Max per screen pixel; only intersecting source seconds are read."""
        if not values or width<=0:return []
        result=[]
        for x in range(width):
            a=max(0,math.floor(self.start+self.span*x/width))
            b=min(len(values),math.ceil(self.start+self.span*(x+1)/width))
            if b>a:result.append((x,max(0.,min(1.,max(values[a:b])))))
        return result
