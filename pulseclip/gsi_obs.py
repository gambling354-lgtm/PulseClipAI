"""Read-only OBS v5 client and local recording journal coordinator.
Never calls StartRecord/StopRecord or changes OBS configuration.
"""
from __future__ import annotations
import base64, hashlib, json, threading, time, uuid
from pathlib import Path
from . import gsi

OUTPUTS=64 # OBS v5 EventSubscription::Outputs

class ProtocolError(Exception):pass

def auth_response(password,salt,challenge):
    secret=base64.b64encode(hashlib.sha256((password+salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret+challenge).encode()).digest()).decode()

class Client:
    def __init__(self,ws,password,event):
        self.ws=ws;self.event=event
        hello=self.read()
        if hello.get('op')!=0:raise ProtocolError('Нужен OBS WebSocket 5.x')
        d=hello['d'];ident={'rpcVersion':1,'eventSubscriptions':OUTPUTS}
        if 'authentication' in d:
            if not password:raise ProtocolError('Укажите пароль сервера OBS')
            a=d['authentication'];ident['authentication']=auth_response(password,a['salt'],a['challenge'])
        self.send(1,ident)
        if self.read().get('op')!=2:raise ProtocolError('OBS не подтвердил подключение')
    def send(self,op,d):self.ws.send(json.dumps({'op':op,'d':d}))
    def read(self):
        payload=self.ws.recv()
        if not payload or len(payload)>1024*1024:raise ProtocolError('Соединение OBS закрыто или ответ слишком большой')
        val=json.loads(payload)
        if not isinstance(val,dict):raise ProtocolError('Некорректный ответ OBS')
        return val
    def status(self):
        ident=uuid.uuid4().hex;start=time.monotonic()
        self.send(6,{'requestType':'GetRecordStatus','requestId':ident})
        while time.monotonic()-start<3:
            msg=self.read();op=msg.get('op');d=msg.get('d',{})
            if op==5:self.event(d);continue
            if op==7 and d.get('requestId')==ident:
                if d.get('requestStatus',{}).get('result') is not True:raise ProtocolError('OBS отклонил GetRecordStatus')
                end=time.monotonic();return d['responseData'],(start+end)/2,end-start
        raise ProtocolError('OBS: ответ на запрос статуса не получен')

class Capture:
    """Monotonic clocks and exact OBS output path, no directory-time guessing."""
    def __init__(self):
        self.lock=threading.Lock();self.samples=[];self.anchors=[];self.active=False;self.invalid=False;self.connected=False;self.last_gsi=None;self.last_valid=None;self.count=0;self.note='Ожидаем запись OBS';self.completed=[]
    def accept(self,s):
        with self.lock:
            self.last_gsi=time.monotonic()
            if s is None:return
            self.last_valid=self.last_gsi
            if self.active:
                if len(self.samples)>=gsi.MAX_SAMPLES:self.invalid=True
                else:self.samples.append(s)
    def begin(self):
        self.samples=[];self.anchors=[];self.active=True;self.invalid=False;self.note='Записываем локальные игровые события'
    def event(self,data):
        name=data.get('eventType');d=data.get('eventData',{})
        with self.lock:
            if name=='RecordFileChanged' and self.active:self.invalid=True;self.note='Разделение файла: будет использован OCR'
            if name!='RecordStateChanged':return
            state=d.get('outputState')
            if state=='OBS_WEBSOCKET_OUTPUT_STARTED':self.begin()
            elif state in ('OBS_WEBSOCKET_OUTPUT_PAUSED','OBS_WEBSOCKET_OUTPUT_RESUMED') and self.active:self.invalid=True;self.note='Пауза записи: будет использован OCR'
            elif state=='OBS_WEBSOCKET_OUTPUT_STOPPED' and self.active:
                path=d.get('outputPath')
                if isinstance(path,str) and Path(path).is_absolute() and not self.invalid and self.anchors:
                    self.completed.append((path,self.samples,self.anchors))
                self.active=False;self.samples=[];self.anchors=[];self.note='Запись завершена; проверяем журнал'
    def poll(self,data,at,rtt):
        with self.lock:
            self.connected=True
            if data.get('outputActive') is True:
                if not self.active:self.begin();self.invalid=True;self.note='Запись уже шла при подключении: нужен следующий старт'
                if data.get('outputPaused') is True:self.invalid=True
                try:duration=gsi.number(data['outputDuration'],0,86400000)/1000
                except (KeyError,ValueError):self.invalid=True;return
                if rtt>.8 or len(self.anchors)>=gsi.MAX_SAMPLES:self.invalid=True;return
                if not self.anchors or at>self.anchors[-1][0]:self.anchors.append((at,duration))
            elif self.active:
                # Missing STOPPED event means there is no trustworthy path.
                self.active=False;self.samples=[];self.anchors=[];self.note='Не получено событие завершения OBS; OCR'
    def disconnected(self,note):
        with self.lock:
            self.active=False;self.connected=False;self.samples=[];self.anchors=[];self.note=note
    def take(self):
        with self.lock:items=self.completed;self.completed=[];return items
    def status(self):
        with self.lock:
            now=time.monotonic()
            return {'obs':self.connected,'gsi':self.last_gsi is not None and now-self.last_gsi<4,'match':self.last_valid is not None and now-self.last_valid<4,'active':self.active,'samples':len(self.samples),'saved':self.count,'note':self.note}

class Bridge:
    def __init__(self,root,token,password,port=4455,*,factory=None,gsi_port=gsi.PORT):
        self.root=Path(root);self.password=password;self.port=int(port);self.capture=Capture();self.stop=threading.Event();self.receiver=gsi.Receiver(token,self.capture.accept,gsi_port);self.factory=factory
        self.thread=threading.Thread(target=self._run,daemon=True,name='PulseClip OBS telemetry');self.receiver.start();self.thread.start()
    def close(self):self.stop.set();self.receiver.close()
    def status(self):return self.capture.status()
    def _run(self):
        try:
            factory=self.factory
            if factory is None:
                from websockets.sync.client import connect
                class Socket:
                    def __init__(self,url):self.conn=connect(url,open_timeout=2,close_timeout=.3,proxy=None,max_size=1024*1024)
                    def recv(self):return self.conn.recv(timeout=2)
                    def send(self,value):self.conn.send(value)
                    def close(self,timeout=None):self.conn.close()
                factory=Socket
        except ImportError:
            self.capture.disconnected('Нет websockets; переустановите зависимости');return
        while not self.stop.is_set():
            ws=None
            try:
                ws=factory(f'ws://127.0.0.1:{self.port}')
                client=Client(ws,self.password,self.capture.event)
                while not self.stop.is_set():
                    result,at,rtt=client.status();self.capture.poll(result,at,rtt)
                    for path,samples,anchors in self.capture.take():self._finish(path,samples,anchors)
                    self.stop.wait(.5)
            except Exception:
                # Credentials, URLs and arbitrary payloads must not enter logs.
                self.capture.disconnected('OBS недоступен. Проверьте WebSocket 5, порт и пароль; повторяем подключение')
                self.stop.wait(2)
            finally:
                if ws is not None:
                    try:ws.close(timeout=.2)
                    except Exception:pass
        self.password=''
    def _finish(self,path,samples,anchors):
        # OBS STOPPED path is absolute. Wait for finalized, stable file identity.
        try:
            if not samples:return
            summary=gsi.summarize(samples,anchors)
            if not summary.get('duration'):return
            p=Path(path);last=None
            for _ in range(8):
                if self.stop.wait(.3):return
                try:
                    identity=gsi.fingerprint(p)
                    if identity==last:break
                    last=identity
                except OSError:last=None
            else:return
            if gsi.fingerprint(p)!=last:return
            gsi.save(self.root,p,summary,expected_identity=last)
            with self.capture.lock:
                self.capture.count+=1;self.capture.note=summary['reason']
        except (OSError,ValueError,TypeError):
            with self.capture.lock:self.capture.note='Не удалось сохранить журнал; используйте OCR'
