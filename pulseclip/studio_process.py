"""Bounded asynchronous subprocess transport; no file/decoder calls on GUI thread."""
from __future__ import annotations
import json, os, queue, subprocess, sys, threading
from .core import spawn
from pathlib import Path

def worker_command(kind="studio"):
    flag="--studio-worker" if kind=="studio" else "--speech-worker"
    if getattr(sys,"frozen",False):
        exe=Path(sys.executable)
        worker=exe.with_name("PulseClipWorker.exe") if os.name=="nt" else exe.with_name("PulseClipWorker")
        if worker.is_file():return [str(worker),flag]
        if exe.stem.casefold()=="pulseclipworker":return [str(exe),flag]
        raise RuntimeError("PulseClipWorker.exe не найден. Переустановите приложение целиком.")
    exe=Path(sys.executable)
    if os.name=="nt" and exe.name.lower()=="pythonw.exe":exe=exe.with_name("python.exe")
    return [str(exe),"-m","pulseclip.studio_worker" if kind=="studio" else "pulseclip.speech_worker"]


class Job:
    def __init__(self,payload):
        self.payload=payload;self.events=queue.Queue();self.cancelled=threading.Event()
        self.process=None;self.finished=threading.Event();self._lock=threading.Lock();self._stdin_lock=threading.Lock();self._progress=None
        threading.Thread(target=self._run,daemon=True).start()
    def _run(self):
        try:
            cmd=worker_command()
            env=dict(os.environ,PYTHONIOENCODING="utf-8",OMP_THREAD_LIMIT="2",OMP_NUM_THREADS="2")
            flags={"creationflags":subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name=="nt" else {}
            p=spawn(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    text=True,encoding="utf-8",errors="replace",env=env,bufsize=1,**flags)
            with self._stdin_lock:
                p.stdin.write(json.dumps(self.payload,ensure_ascii=True)+"\n");p.stdin.flush()
                self.process=p
            if self.cancelled.is_set():self._send_cancel()
            terminal=False
            for line in p.stdout:
                try:event=json.loads(line)
                except ValueError:continue
                if event["kind"]=="progress":
                    with self._lock:self._progress=event["data"]
                else:
                    if event["kind"] in ("done","cancel","error"):terminal=True
                    self.events.put(event)
            p.wait()
            if not terminal:self.events.put({"kind":"error","data":f"Рабочий процесс завершился без результата (код {p.returncode})"})
        except Exception as e:self.events.put({"kind":"error","data":str(e)})
        finally:
            p=self.process
            if p:
                for pipe in (p.stdin,p.stdout):
                    if pipe:
                        try:pipe.close()
                        except OSError:pass
                if p.poll() is None:p.terminate()
            self.finished.set()
    def progress(self):
        with self._lock:p=self._progress;self._progress=None;return p
    def _send_cancel(self):
        with self._stdin_lock:
            p=self.process
            if p and p.stdin:
                try:p.stdin.write("cancel\n");p.stdin.flush()
                except (OSError,ValueError):pass
    def cancel(self):
        self.cancelled.set();threading.Thread(target=self._send_cancel,daemon=True).start()
