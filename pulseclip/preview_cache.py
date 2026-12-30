"""Small thread-safe, byte-bounded in-memory preview cache."""
from __future__ import annotations
from collections import OrderedDict
from threading import RLock

class PreviewCache:
    def __init__(self,max_bytes=24*1024*1024,max_items=100):
        if max_bytes<=0 or max_items<=0:raise ValueError("Некорректный лимит предпросмотра")
        self.max_bytes=max_bytes;self.max_items=max_items;self._lock=RLock();self._rows=OrderedDict();self._size=0
    @property
    def size(self):
        with self._lock:return self._size
    def __len__(self):
        with self._lock:return len(self._rows)
    def get(self,key):
        with self._lock:
            data=self._rows.get(key)
            if data is not None:self._rows.move_to_end(key)
            return data
    def put(self,key,data):
        if not isinstance(data,bytes) or not data or len(data)>self.max_bytes:return False
        with self._lock:
            previous=self._rows.pop(key,None)
            if previous is not None:self._size-=len(previous)
            self._rows[key]=data;self._size+=len(data)
            while len(self._rows)>self.max_items or self._size>self.max_bytes:
                _,old=self._rows.popitem(last=False);self._size-=len(old)
        return True
    def clear(self):
        with self._lock:self._rows.clear();self._size=0

def key(identity,at,layout,width,height,pan):
    return (tuple(identity),round(float(at),3),layout,int(width),int(height),tuple(pan) if pan is not None and layout else None)
