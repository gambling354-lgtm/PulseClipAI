"""Aspect-ratio preserving layout for the preview surface."""
from __future__ import annotations

def fit_box(available_width,available_height,source_width=1920,source_height=1080,*,max_width=1600,max_height=900):
    aw=max(1,min(int(available_width),max_width));ah=max(1,min(int(available_height),max_height))
    sw=max(1,int(source_width));sh=max(1,int(source_height))
    scale=min(aw/sw,ah/sh)
    return max(1,min(aw,round(sw*scale))),max(1,min(ah,round(sh*scale)))
