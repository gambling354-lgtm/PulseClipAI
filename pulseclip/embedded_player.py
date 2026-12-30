"""Optional VLC 3 local native renderer. No Tk or VLC calls on the UI event loop."""
from __future__ import annotations
import ctypes as C
import ctypes.util
import os, sys, json, time, threading, queue
from pathlib import Path

class PlayerUnavailable(RuntimeError):pass

def vlc_library():
    if os.name=="nt":
        candidates=[]
        for folder in (Path(sys.executable).parent,Path(__file__).resolve().parents[1]):
            try:
                value=json.loads((folder/"runtime_paths.json").read_text(encoding="utf-8-sig")).get("vlc")
                if isinstance(value,str):
                    p=Path(value)
                    if p.is_absolute():candidates.append(p.parent/"libvlc.dll")
            except (OSError,ValueError,TypeError):pass
        for key in ("ProgramW6432","ProgramFiles","LOCALAPPDATA"):
            if os.environ.get(key):
                base=Path(os.environ[key])
                candidates.append(base/"VideoLAN"/"VLC"/"libvlc.dll")
                if key=="LOCALAPPDATA":candidates.append(base/"Programs"/"VideoLAN"/"VLC"/"libvlc.dll")
        for p in candidates:
            if p.is_file() and (p.parent/"plugins").is_dir():
                return str(p)
        raise PlayerUnavailable("VLC x64 не найден. Запустите Install_or_Update.bat или установите VLC.")
    name=C.util.find_library("vlc")
    if not name:raise PlayerUnavailable("Библиотека VLC не установлена.")
    return name

class VLCBackend:
    def __init__(self,handle,source,start,end):
        self.lib=None;self.instance=None;self.player=None;self.media=None;self.directory=None
        try:
            path=vlc_library()
            if os.name=="nt":self.directory=os.add_dll_directory(str(Path(path).parent))
            self.lib=C.CDLL(path)
            ptr=C.c_void_p;integer=C.c_int;ms=C.c_int64;string=C.c_char_p
            specs={
                "libvlc_get_version":(string,[]),"libvlc_new":(ptr,[integer,C.POINTER(string)]),"libvlc_release":(None,[ptr]),
                "libvlc_media_new_path":(ptr,[ptr,string]),"libvlc_media_add_option":(None,[ptr,string]),"libvlc_media_release":(None,[ptr]),
                "libvlc_media_player_new":(ptr,[ptr]),"libvlc_media_player_set_media":(None,[ptr,ptr]),
                "libvlc_media_player_release":(None,[ptr]),"libvlc_media_player_play":(integer,[ptr]),
                "libvlc_media_player_stop":(None,[ptr]),"libvlc_media_player_get_state":(integer,[ptr]),
                "libvlc_media_player_get_time":(ms,[ptr]),"libvlc_media_player_set_time":(None,[ptr,ms]),"libvlc_media_player_set_pause":(None,[ptr,integer]),
                "libvlc_video_set_mouse_input":(None,[ptr,C.c_uint]),"libvlc_video_set_key_input":(None,[ptr,C.c_uint]),
                "libvlc_audio_set_volume":(integer,[ptr,integer]),
            }
            specs["libvlc_media_player_set_hwnd" if os.name=="nt" else "libvlc_media_player_set_xwindow"]=(None,[ptr,ptr if os.name=="nt" else C.c_uint32])
            for name,(result,args) in specs.items():
                f=getattr(self.lib,name);f.restype=result;f.argtypes=args
            version=(self.lib.libvlc_get_version() or b"").decode("ascii","replace")
            if not version.startswith("3."):raise PlayerUnavailable("Для встроенного предпросмотра нужна VLC 3.x x64.")
            opts=[b"--no-video-title-show",b"--no-osd",b"--no-sub-autodetect-file",b"--no-metadata-network-access",b"--quiet"]
            argv=(string*len(opts))(*opts)
            self.instance=self.lib.libvlc_new(len(opts),argv)
            if not self.instance:raise PlayerUnavailable("Не удалось инициализировать VLC.")
            self.player=self.lib.libvlc_media_player_new(self.instance)
            self.media=self.lib.libvlc_media_new_path(self.instance,os.fsencode(str(Path(source).resolve())) if os.name!="nt" else str(Path(source).resolve()).encode("utf-8"))
            if not self.player or not self.media:raise PlayerUnavailable("VLC не открыл видео.")
            for opt in (f":start-time={start:.3f}",f":stop-time={end:.3f}"):
                self.lib.libvlc_media_add_option(self.media,opt.encode("ascii"))
            self.lib.libvlc_media_player_set_media(self.player,self.media)
            self.lib.libvlc_video_set_mouse_input(self.player,0);self.lib.libvlc_video_set_key_input(self.player,0)
            if os.name=="nt":self.lib.libvlc_media_player_set_hwnd(self.player,C.c_void_p(handle))
            else:self.lib.libvlc_media_player_set_xwindow(self.player,int(handle))
        except (OSError,AttributeError,PlayerUnavailable) as e:
            self.close()
            raise PlayerUnavailable(str(e)) from e
    def play(self):
        if self.lib.libvlc_media_player_play(self.player)!=0:raise PlayerUnavailable("VLC не начал воспроизведение.")
    def state(self):return self.lib.libvlc_media_player_get_state(self.player)
    def time(self):return self.lib.libvlc_media_player_get_time(self.player)/1000.
    def seek(self,at):self.lib.libvlc_media_player_set_time(self.player,round(at*1000))
    def pause(self,value):self.lib.libvlc_media_player_set_pause(self.player,int(value))
    def volume(self,value):self.lib.libvlc_audio_set_volume(self.player,max(0,min(100,int(value))))
    def close(self):
        if self.player:
            self.lib.libvlc_media_player_stop(self.player);self.lib.libvlc_media_player_release(self.player);self.player=None
        if self.media:self.lib.libvlc_media_release(self.media);self.media=None
        if self.instance:self.lib.libvlc_release(self.instance);self.instance=None
        if self.directory:self.directory.close();self.directory=None

class EmbeddedSession:
    """All native player operations serialized on a single daemon thread."""
    def __init__(self,handle,source,start,end,*,volume=80,position=None,backend=VLCBackend,offset=0):
        self.events=queue.Queue();self.commands=queue.Queue();self.stop_event=threading.Event();self.done=threading.Event()
        self.offset=float(offset);self.start=float(start);self.end=float(end);self.paused=False;self.last_time=self.start if position is None else self.clamp(position);self.initial=self.last_time;self.seek_id=0
        self.thread=threading.Thread(target=self._run,args=(handle,source,volume,backend),daemon=True);self.thread.start()
    def stop(self):self.stop_event.set()
    def toggle(self):
        if not self.stop_event.is_set() and not self.done.is_set():
            self.paused=not self.paused;self.commands.put(("pause",self.paused))
            return self.paused
        return False
    def clamp(self,at):return max(self.start,min(max(self.start,self.end-.05),float(at)))
    def seek(self,at):
        if self.stop_event.is_set() or self.done.is_set():return
        self.seek_id+=1
        self.last_time=self.clamp(at)
        self.commands.put(("seek",(self.seek_id,self.last_time)))
    def set_volume(self,value):self.commands.put(("volume",value))
    def _run(self,handle,source,volume,backend):
        p=None;error=None
        try:
            p=backend(handle,source,self.initial-self.offset,self.end-self.offset)
            if self.stop_event.is_set():return
            p.play();p.volume(volume);self.events.put(("started",None))
            started=time.monotonic();last_emit=0.;applied=0;pending=None;seek_until=0.;target=self.initial
            while not self.stop_event.wait(.05):
                # Apply the latest volume and pause states on the native thread.
                while True:
                    try:cmd,val=self.commands.get_nowait()
                    except queue.Empty:break
                    if cmd=="pause":p.pause(val)
                    elif cmd=="volume":p.volume(val)
                    elif cmd=="seek":pending=val
                state=p.state()
                if pending is not None and state in (3,4):
                    applied,target=pending;pending=None;p.seek(target-self.offset);seek_until=time.monotonic()+1.5
                at=p.time()
                if at>=0:at+=self.offset
                now=time.monotonic()
                # Suppress stale decoder timestamps until the seek lands.
                if seek_until and (abs(at-target)<=1.0 or now>=seek_until):seek_until=0.
                if applied==self.seek_id and pending is None and not seek_until and at>=self.start-.5:
                    self.last_time=max(self.start,min(self.end,at))
                if now-last_emit>=.15 and applied==self.seek_id and pending is None:
                    self.events.put(("time",(applied,self.last_time)));last_emit=now
                if state==7:raise PlayerUnavailable("Ошибка декодирования VLC.")
                if state in (5,6) and time.monotonic()-started>.4:break
                if at>=self.end and not seek_until and pending is None:break
                if state in (0,1,2) and time.monotonic()-started>15:raise PlayerUnavailable("VLC не смог начать воспроизведение.")
        except Exception as e:error=str(e)
        finally:
            if p:
                try:p.close()
                except Exception as e:error=error or str(e)
            if error:self.events.put(("error",error))
            self.events.put(("done",self.last_time));self.done.set()
