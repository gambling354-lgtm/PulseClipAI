"""Local, read-only Dota telemetry. No process memory or external requests.
Only normal local-player snapshots are accepted; raw payloads are never saved.
"""
from __future__ import annotations
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib, hmac, json, math, os, secrets, tempfile, threading, time
from pathlib import Path
from .cache import fingerprint
from .playerkills import Kill

PORT=53041
MAX_BODY=256*1024
PRE='DOTA_GAMERULES_STATE_PRE_GAME'
PLAY='DOTA_GAMERULES_STATE_GAME_IN_PROGRESS'
POST='DOTA_GAMERULES_STATE_POST_GAME'
STATES={PRE,PLAY,POST}
MAX_SAMPLES=100000
MAX_GAP=5.0

@dataclass(frozen=True)
class Snapshot:
    at: float
    match: str
    state: str
    clock: float
    kills: int
    deaths: int
    assists: int
    hp: int|None
    alive: bool|None
    hero: int|None=None

def number(x,minimum,maximum):
    if type(x) not in (int,float) or not math.isfinite(x) or not minimum<=x<=maximum:
        raise ValueError('Некорректное число')
    return x

def parse(payload,at):
    """Strictly ignore spectator/team dictionaries, menus and unidentified matches."""
    try:
        p,m,h=payload['player'],payload['map'],payload.get('hero',{})
        if p.get('activity')!='playing' or p.get('team_name') not in ('radiant','dire'):return None
        state=m['game_state'];match=str(m['matchid'])
        if state not in STATES or not match.isascii() or not match.isdigit() or not 1<=len(match)<=22 or int(match)==0:return None
        kda=tuple(p[k] for k in ('kills','deaths','assists'))
        if any(type(x) is not int or not 0<=x<=200 for x in kda):return None
        clock=number(m['clock_time'],-900,86400)
        hp=h.get('health_percent');hp=hp if type(hp) is int and 0<=hp<=100 else None
        alive=h.get('alive');alive=alive if type(alive) is bool else None
        hero=h.get("id");hero=hero if type(hero) is int and hero>0 else None
        return Snapshot(float(at),match,state,clock,*kda,hp,alive,hero)
    except (AttributeError,KeyError,TypeError,ValueError,OverflowError):return None

def config(token,port=PORT):
    if not isinstance(token,str) or len(token)!=64 or any(c not in '0123456789abcdef' for c in token):raise ValueError('Некорректный токен')
    return f'''"PulseClip AI local telemetry"
{{
    "uri" "http://127.0.0.1:{port}/gsi"
    "timeout" "2.0"
    "buffer" "0.1"
    "throttle" "0.25"
    "heartbeat" "1.0"
    "auth" {{ "token" "{token}" }}
    "data" {{ "map" "1" "player" "1" "hero" "1" }}
}}
'''

def local_token(root):
    p=Path(root)/'gsi_token.txt';p.parent.mkdir(parents=True,exist_ok=True)
    try:
        t=p.read_text(encoding='ascii').strip();config(t);return t
    except (OSError,ValueError):pass
    t=secrets.token_hex(32)
    try:
        with p.open('x',encoding='ascii') as f:f.write(t)
    except FileExistsError:
        t=p.read_text(encoding='ascii').strip();config(t)
    return t

class Receiver:
    def __init__(self,token,accept,port=PORT):
        self.token=token;self.accept=accept
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup();self.connection.settimeout(2)
            def log_message(self,*args):pass
            def reply(self,code):
                self.send_response(code);self.send_header('Content-Length','0');self.end_headers()
            def do_POST(self):
                if self.path!='/gsi':return self.reply(404)
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=MAX_BODY:return self.reply(413)
                    body=self.rfile.read(length)
                    if len(body)!=length:return self.reply(400)
                    data=json.loads(body)
                    auth=data.get('auth',{}).get('token')
                    if not isinstance(auth,str) or not hmac.compare_digest(auth.encode('utf-8'),owner.token.encode('ascii')):return self.reply(403)
                    owner.accept(parse(data,time.monotonic()))
                except (ValueError,TypeError,AttributeError,OSError,RecursionError):return self.reply(400)
                self.reply(200)
        self.server=HTTPServer(('127.0.0.1',port),Handler)
        self.server.timeout=.25
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self._loop,daemon=True,name='PulseClip GSI receiver')
    def _loop(self):
        try:
            while not self.stop.is_set():self.server.handle_request()
        finally:self.server.server_close()
    def start(self):self.thread.start()
    def close(self):self.stop.set()
    @property
    def port(self):return self.server.server_address[1]

def summarize(samples,anchors,invalid=False):
    """Interpolate between measured OBS outputDuration samples; never guess across pauses/gaps.
    Full-match status requires observed match start AND postgame and uninterrupted KDA.
    """
    from bisect import bisect_right
    anchors=sorted(anchors);ats=[a[0] for a in anchors]
    result={'version':1,'complete':False,'events':[],'participation':[],'observations':0,'reason':'Неполный журнал GSI'}
    if invalid or len(anchors)<2 or any(b[0]<=a[0] or b[1]<a[1] or abs((b[1]-a[1])-(b[0]-a[0]))>1.5 or b[0]-a[0]>3 for a,b in zip(anchors,anchors[1:])):
        result['reason']='Часы записи OBS прервались или запись поставлена на паузу';return result
    def video_time(t):
        i=bisect_right(ats,t)-1
        if i<0 or i>=len(ats)-1:return None
        a,b=anchors[i],anchors[i+1]
        if b[0]-a[0]>3:return None
        return a[1]+(b[1]-a[1])*(t-a[0])/(b[0]-a[0])
    previous=None;broken=False;start=False;end=False;match=None;hp_rows=[]
    for s in sorted(samples,key=lambda x:x.at):
        vt=video_time(s.at)
        if vt is None:continue
        result['observations']+=1
        if match is None:match=s.match;start=s.clock<=0 and s.kills==0 and s.deaths==0 and s.assists==0 and s.state in (PRE,PLAY)
        if match!=s.match:broken=True;previous=None;continue
        if s.state==PLAY:hp_rows.append((vt,s))
        if previous:
            old,old_v=previous
            delta=s.kills-old.kills
            if s.at-old.at>MAX_GAP or s.at<=old.at or min(delta,s.deaths-old.deaths,s.assists-old.assists)<0 or delta>5 or s.clock<old.clock-10:
                broken=True
            elif s.state in (PLAY,POST) and old.state in (PRE,PLAY):
                uncertainty=round(max(.35,vt-old_v+.25),3)
                if uncertainty<=4:
                    for kind,n,limit in (('assist',s.assists-old.assists,3),('death',s.deaths-old.deaths,1)):
                        if 0<n<=limit:result['participation'].append({'kind':kind,'time':round(vt,3),'count':n,'uncertainty':uncertainty,'source':'Dota GSI + OBS'})
                if delta:result['events'].append({'time':round(vt,3),'count':delta,'provenance':'Dota GSI + OBS','uncertainty':round(max(.35,vt-old_v+.25),3)})
        if s.state==POST:end=True
        previous=(s,vt)
    result['complete']=bool(match and start and end and not broken and result['observations']>=3)
    result['reason']='Полный матч GSI, часы OBS' if result['complete'] else 'Журнал частичный: возможны пропуски; для полного поиска нужен OCR'
    result['duration']=anchors[-1][1]
    usable=sum(s.hp is not None and s.alive is not None and s.hero is not None for _,s in hp_rows)
    result['hp_coverage']=usable/max(1,len(hp_rows));result['hp_events']=health_events(hp_rows)
    return result

def health_events(rows):
    """Low HP -> sustained restoration, with no observed death or hero switch.
    Only an editorial candidate: fountain, healing items, etc. can be ordinary.
    """
    out=[];previous=None;high_at=None;low_at=None;low_count=0;recover_at=None;recover_count=0;min_hp=100;cooldown=-1
    for t,s in rows:
        valid=s.hp is not None and s.alive is True and s.hero is not None
        continuity=previous is not None and 0<t-previous[0]<=2.5 and s.match==previous[1].match and s.hero==previous[1].hero and s.deaths==previous[1].deaths
        if not valid or not continuity:
            high_at=low_at=recover_at=None;low_count=recover_count=0;min_hp=100
        previous=(t,s)
        if not valid:continue
        if low_at is not None and t-low_at>32:
            low_at=recover_at=None;low_count=recover_count=0;min_hp=100
        if low_at is None:
            if s.hp>=50:high_at=t
            elif s.hp<=15 and t>=cooldown and high_at is not None and 0<t-high_at<=18:
                low_at=t;low_count=1;min_hp=s.hp
            continue
        min_hp=min(min_hp,s.hp)
        if s.hp<=20:
            low_count+=1;recover_at=None;recover_count=0
        elif s.hp>=50 and low_count>=2:
            if recover_at is None:recover_at=t
            recover_count+=1
            if recover_count>=2 and t-recover_at>=.2:
                out.append({'low_at':round(low_at,3),'recovered_at':round(recover_at,3),'min_hp':min_hp});cooldown=t+25
                high_at=t;low_at=recover_at=None;low_count=recover_count=0;min_hp=100
        else:recover_at=None;recover_count=0
    return out

def health_clips(journal,duration):
    from .core import Clip
    out=[]
    for r in journal.get('hp_events',[]):
        a,b=r['low_at'],r['recovered_at']
        if 0<=a<b<duration:
            out.append(Clip(max(0,a-15),min(duration,b+12),80,[f"GSI: здоровье снизилось до {r['min_hp']}% и восстановилось до ≥50%","Не было изменения счётчика смертей на непрерывных наблюдениях; причина восстановления неизвестна"],category="Кандидат • низкое HP (GSI)",anchor=a,score_details={'hp_recovery':True,'low_at':a,'recovered_at':b,'gsi_hp':True}))
    return out

def journal_path(root,identity):
    key=hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
    return Path(root)/'gsi_journals'/(key+'.json')

def save(root,path,summary,expected_identity=None):
    identity=fingerprint(path)
    if expected_identity is not None and identity!=expected_identity:raise ValueError("Запись изменилась после остановки")
    dest=journal_path(root,identity);dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=dest.parent,delete=False) as f:
        tmp=Path(f.name);json.dump({'identity':identity,**summary},f,ensure_ascii=False)
    try:tmp.replace(dest)
    finally:tmp.unlink(missing_ok=True)
    return dest

def load(root,identity,duration):
    p=journal_path(root,identity)
    try:
        if p.stat().st_size>4*1024*1024:return None
        d=json.loads(p.read_text(encoding='utf-8'))
        if d['identity']!=identity or d['version']!=1 or abs(number(d['duration'],0,86400)-duration)>max(3,duration*.002):return None
        rows=d['events']
        if not isinstance(rows,list) or len(rows)>5000:return None
        events=[]
        for r in rows:
            t=number(r['time'],0,duration);n=r['count'];u=number(r['uncertainty'],0,MAX_GAP+1)
            if type(n) is not int or not 1<=n<=5:return None
            events.append(Kill(t,n,'Dota GSI + OBS',u))
        hp=[];coverage=number(d.get('hp_coverage',0),0,1)
        raw=d.get('hp_events',[])
        if not isinstance(raw,list) or len(raw)>5000:return None
        for r in raw:
            a=number(r['low_at'],0,duration);b=number(r['recovered_at'],0,duration);low=r['min_hp']
            if not 0<b-a<=32 or type(low) is not int or not 0<=low<=15:return None
            hp.append({'low_at':a,'recovered_at':b,'min_hp':low})
        from .participation import validate
        participation=validate(d.get('participation',[]),duration)
        return {'events':events,'participation':participation,'participation_available':'participation' in d,'complete':d.get('complete') is True,'reason':str(d.get('reason',''))[:300],'hp_coverage':coverage,'hp_events':hp}

    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):return None
