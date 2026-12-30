"""Small native ttk skin: nine-slice rounded images, no extra dependencies."""
from __future__ import annotations
import tkinter as tk
from math import sqrt

def rounded_spans(size, radius):
    """Integer scanline geometry for a symmetric rounded square."""
    if not 1 <= radius <= size//2:raise ValueError("Invalid corner radius")
    for y in range(size):
        dy=max(0,radius-.5-y,y-(size-radius-.5))
        inset=max(0,round(radius-sqrt(max(0,radius*radius-dy*dy))))
        yield inset,size-inset

def rounded_image(root,fill,outline,radius=9,size=25):
    image=tk.PhotoImage(master=root,width=size,height=size)
    for y,(a,b) in enumerate(rounded_spans(size,radius)):
        image.put(outline,to=(a,y,b,y+1))
    for y,(a,b) in enumerate(rounded_spans(size-2,radius-1),1):
        image.put(fill,to=(a+1,y,b+1,y+1))
    return image

def install(root,style,palette):
    """Return image references (Tk does not retain them automatically).
    Native TButton widget states/keyboard commands stay intact.
    """
    refs=[];root._pulse_theme_images=refs
    def picture(fill,outline,radius=9):
        im=rounded_image(root,fill,outline,radius);refs.append(im);return im
    def surface(name,colors):
        images=[picture(*c) for c in colors]
        style.element_create(name,'image',images[0],
            ('disabled',images[3]),('pressed',images[2]),('active',images[1]),
            ('focus',images[4]),border=11,sticky='nsew')
    bg,panel,field,line,accent=palette
    surface('Pulse.Secondary.surface',[(field,line),('#30263e','#66507d'),('#392a50',accent),(panel,line),(field,accent)])
    surface('Pulse.Accent.surface',[(accent,accent),('#a277fa','#a277fa'),('#7846dc','#7846dc'),(field,line),(accent,'#f1e8ff')])
    card=picture(panel,line,10)
    style.element_create('Pulse.Card.surface','image',card,border=11,sticky='nsew')
    style.layout('Card.TFrame',[('Pulse.Card.surface',{'sticky':'nsew'})])
    for name,element in [('TButton','Pulse.Secondary.surface'),('Accent.TButton','Pulse.Accent.surface')]:
        style.layout(name,[(element,{'sticky':'nsew','children':[('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
    return refs
