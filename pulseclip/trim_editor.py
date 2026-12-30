"""Small non-destructive timeline model and Tk visual editor."""
from __future__ import annotations
from dataclasses import dataclass
import math
import tkinter as tk

def timestamp(t):
    t=max(0.,float(t));minutes=int(t)//60;seconds=t-minutes*60
    return f"{minutes:02d}:{seconds:04.1f}"

@dataclass
class TrimModel:
    duration:float
    start:float
    end:float
    lo:float=0.
    hi:float=1.
    def __post_init__(self):
        if not math.isfinite(self.duration) or self.duration<=0:raise ValueError("Invalid source duration")
        self.set_bounds(self.start,self.end);self.focus()
    @property
    def min_span(self):return min(.1,self.duration)
    def set_bounds(self,a,b):
        if not math.isfinite(a) or not math.isfinite(b) or not 0<=a<b<=self.duration+.01:raise ValueError("Invalid trim boundaries")
        self.start=max(0.,min(float(a),self.duration-self.min_span))
        self.end=min(self.duration,max(float(b),self.start+self.min_span))
    def focus(self):
        length=self.end-self.start
        margin=max(15.,min(60.,length*.6))
        self.lo=max(0.,self.start-margin);self.hi=min(self.duration,self.end+margin)
    def full(self):self.lo=0.;self.hi=self.duration
    def zoom(self,factor):
        span=min(self.duration,max(min(2.,self.duration),(self.hi-self.lo)*factor))
        middle=(self.lo+self.hi)/2
        self.lo=max(0.,min(middle-span/2,self.duration-span));self.hi=self.lo+span
    def move(self,edge,value):
        if not math.isfinite(value):return self.start,self.end
        if edge=="start":self.start=max(0.,min(value,self.end-self.min_span))
        elif edge=="end":self.end=min(self.duration,max(value,self.start+self.min_span))
        else:raise ValueError("Unknown trim edge")
        return self.start,self.end
    def reveal(self):
        if self.start<self.lo or self.end>self.hi:self.focus()
    def x_at(self,t,width):
        return 12+(width-24)*(t-self.lo)/max(.001,self.hi-self.lo)
    def time_at(self,x,width):
        return max(self.lo,min(self.hi,self.lo+(x-12)/max(1,width-24)*(self.hi-self.lo)))

class TrimTimeline(tk.Canvas):
    def __init__(self,parent,on_change,on_seek,is_busy=lambda:False,**kw):
        super().__init__(parent,height=78,bg="#21192e",highlightthickness=0,**kw)
        self.model=None;self.markers=[];self.playhead=None;self.grab=None;self.waveforms=[];self.wave_hz=5
        self.on_change=on_change;self.on_seek=on_seek;self.is_busy=is_busy
        self.bind("<Configure>",lambda e:self.draw())
        self.bind("<ButtonPress-1>",self.press);self.bind("<B1-Motion>",self.drag);self.bind("<ButtonRelease-1>",self.release)
    def set_clip(self,duration,a,b,markers=(),playhead=None,*,focus=True):
        if not self.model or self.model.duration!=duration:
            self.model=TrimModel(duration,a,b)
        else:
            self.model.set_bounds(a,b)
            if focus:self.model.focus()
            else:self.model.reveal()
        self.markers=[float(t) for t in markers if isinstance(t,(int,float)) and math.isfinite(t)]
        self.playhead=playhead;self.draw()
    def clear(self):self.model=None;self.markers=[];self.playhead=None;self.draw()
    def set_waveforms(self,hz,tracks):
        self.wave_hz=hz;self.waveforms=tracks
        self.configure(height=78+26*len(tracks));self.draw()
    def set_playhead(self,t):
        self.playhead=t
        if self.model and not self.grab:self.draw_playhead()
    def zoom(self,factor):
        if self.model and not self.is_busy():self.model.zoom(factor);self.draw()
    def full(self):
        if self.model and not self.is_busy():self.model.full();self.draw()
    def focus(self):
        if self.model and not self.is_busy():self.model.focus();self.draw()
    def draw(self):
        self.delete("all");w=max(1,self.winfo_width());h=max(40,self.winfo_height())
        if self.model is None:
            self.create_text(w/2,h/2,text="Выберите момент для монтажа",fill="#a99dbd",font=("Segoe UI",10));return
        m=self.model
        if w<30:return
        x1,x2=m.x_at(m.start,w),m.x_at(m.end,w)
        track_bottom=h-23-26*len(self.waveforms)
        track_bottom=max(46,track_bottom)
        self.create_rectangle(12,21,w-12,track_bottom,fill="#30263f",outline="")
        for i in range(5):
            t=m.lo+(m.hi-m.lo)*i/4;x=m.x_at(t,w)
            self.create_line(x,17,x,21,fill="#9a87bd")
            self.create_text(x,9,text=timestamp(t),anchor="w" if i==0 else "e" if i==4 else "center",fill="#a99dbd",font=("Segoe UI",9))
        if x1<w-12 and x2>12:
            a=max(12,x1);b=min(w-12,x2)
            self.create_rectangle(a,21,b,track_bottom,fill="#6942c1",outline="")
            for t in self.markers:
                if m.lo<=t<=m.hi:
                    x=m.x_at(t,w);self.create_line(x,22,x,track_bottom-1,fill="#f7c96a",width=2)
            for x in (x1,x2):
                if 12<=x<=w-12:
                    self.create_rectangle(x-4,17,x+4,track_bottom+4,fill="#d8c6ff",outline="")
                    self.create_line(x,25,x,track_bottom-4,fill="#8051e8",width=1)
        for j,(label,values) in enumerate(self.waveforms):
            top=track_bottom+5+j*26;center=top+11
            self.create_rectangle(12,top,w-12,top+22,fill=("#17352f" if j==0 else "#332745"),outline="")
            # At most one line per ~3px. Aggregate maxima so short peaks remain visible.
            if values:
                for x in range(13,w-12,3):
                    a=max(0,int(m.time_at(x,w)*self.wave_hz));b=min(len(values),max(a+1,int(m.time_at(x+3,w)*self.wave_hz)+1))
                    if a>=b:continue
                    amp=min(10,max(1,10*max(values[a:b])**.6))
                    self.create_line(x,center-amp,x,center+amp,fill=("#65cbb5" if j==0 else "#bc97f9"))
            self.create_rectangle(14,top+2,91,top+20,fill="#191421",outline="")
            self.create_text(18,center,text=label,anchor="w",fill="#e1d8ee",font=("Segoe UI",8))
        self.create_text(w/2,h-9,text=f"{timestamp(m.start)}  —  {timestamp(m.end)}   •   {m.end-m.start:.1f} с",fill="#f8f5ff",font=("Segoe UI",10,"bold"))
        self.draw_playhead()
    def draw_playhead(self):
        self.delete("playhead")
        m=self.model
        if not m or self.playhead is None or not m.lo<=self.playhead<=m.hi:return
        x=m.x_at(self.playhead,max(1,self.winfo_width()));h=self.winfo_height()
        self.create_line(x,15,x,h-19,fill="#ffffff",width=2,tags="playhead")
        self.create_polygon(x-4,15,x+4,15,x,21,fill="#ffffff",outline="",tags="playhead")
    def press(self,e):
        if not self.model or self.is_busy():return
        w=self.winfo_width();m=self.model
        near=[(abs(e.x-m.x_at(t,w)),edge) for edge,t in (("start",m.start),("end",m.end)) if m.lo<=t<=m.hi]
        if e.y<=self.winfo_height()-19-26*len(self.waveforms) and near and min(near)[0]<=12:self.grab=min(near)[1];self.configure(cursor="sb_h_double_arrow")
        else:self.grab="seek"
    def drag(self,e):
        if not self.model or not self.grab or self.is_busy():return
        t=self.model.time_at(e.x,self.winfo_width())
        if self.grab=="seek":self.playhead=t
        else:self.model.move(self.grab,t)
        self.draw()
    def release(self,e):
        if not self.model or not self.grab:return
        edge=self.grab;self.grab=None;self.configure(cursor="")
        if self.is_busy():return
        t=self.model.time_at(e.x,self.winfo_width())
        if edge=="seek":self.playhead=t;self.on_seek(t)
        else:
            a,b=self.model.move(edge,t);self.on_change(a,b,edge)
        self.draw()
