"""Per-clip composition and explicitly chosen fixed crop position."""
from __future__ import annotations
import math
LAYOUTS=("fit","crop","follow","dual","smart_dual")
def position(value):
    if value is None:return None
    if not isinstance(value,(list,tuple)) or len(value)!=2:raise ValueError("Координаты кадрирования: две величины от 0 до 1")
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1 for v in value):raise ValueError("Координаты кадрирования: от 0 до 1")
    return tuple(float(v) for v in value)
def settings(layout="",manual=None):
    if layout and layout not in LAYOUTS:raise ValueError("Неизвестная компоновка")
    p=position(manual)
    return {"layout":layout,"position":list(p) if p is not None else None}
def resolve(clip,default_layout):
    if default_layout not in LAYOUTS:raise ValueError("Неизвестная компоновка")
    cfg=getattr(clip,"framing",{}) or {}
    if not isinstance(cfg,dict):cfg={}
    layout=cfg.get("layout") or default_layout
    if layout not in LAYOUTS:layout=default_layout
    try:p=position(cfg.get("position"))
    except ValueError:p=None
    return layout,p
def crop_expression(p):
    p=position(p) or (.5,.5)
    return f"(iw-ow)*{p[0]:.6f}",f"(ih-oh)*{p[1]:.6f}"

def tracking_target(clip):
    cfg=getattr(clip,"framing",{}) or {}
    if not isinstance(cfg,dict):return None
    try:
        if abs(float(cfg.get("target_start",-1))-clip.start)>.05:return None
        return position(cfg.get("target"))
    except (ValueError,TypeError):return None

def zoom_value(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 1<=value<=2:
        return 1.
    return float(value)
def clip_zoom(clip):
    cfg=getattr(clip,"framing",{}) or {}
    return zoom_value(cfg.get("zoom",1) if isinstance(cfg,dict) else 1)
