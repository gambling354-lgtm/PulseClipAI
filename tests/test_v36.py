"""Synthetic GSI and OBS protocol tests; actual local HTTP socket, fake OBS transport."""
import json, tempfile, time, unittest, threading, urllib.request, urllib.error, http.client
from pathlib import Path
from dataclasses import asdict
from unittest.mock import patch
from pulseclip import gsi, gsi_obs, core, storage, studio_worker, studio_prefs
from pulseclip.cache import fingerprint

def payload(k=0,d=0,a=0,clock=0,state=gsi.PLAY,match='123456789'):
    return {'auth':{'token':'a'*64},'player':{'activity':'playing','team_name':'radiant','kills':k,'deaths':d,'assists':a},'map':{'clock_time':clock,'game_state':state,'matchid':match},'hero':{'id':74,'health_percent':15,'alive':True}}
def snapshots():
    return [gsi.parse(payload(k=int(i>=3)+int(i>=6),d=int(i>=5),clock=i-1,state=gsi.PRE if i==0 else gsi.POST if i==9 else gsi.PLAY),100+i+.2) for i in range(10)]
def anchors():return [(100+i,float(i+20)) for i in range(12)]

class GsiTests(unittest.TestCase):
    def test_strict_player(self):
        x=payload(2,1,3);s=gsi.parse(x,10);self.assertEqual((s.kills,s.deaths,s.assists,s.hp),(2,1,3,15))
        x['player']={'team2':{'player0':x['player']}};self.assertIsNone(gsi.parse(x,10))
        x=payload();x['player']['activity']='menu';self.assertIsNone(gsi.parse(x,10))
        x=payload();x['player']['kills']=True;self.assertIsNone(gsi.parse(x,10))
        self.assertIsNone(gsi.parse(payload(match='0'),10));self.assertIsNone(gsi.parse(payload(clock=float('nan')),10))
    def test_complete_match(self):
        r=gsi.summarize(snapshots(),anchors());self.assertTrue(r['complete']);self.assertEqual(len(r['events']),2)
        self.assertAlmostEqual(r['events'][0]['time'],23.2);self.assertAlmostEqual(r['events'][1]['time'],26.2)
        self.assertTrue(all(x['count']==1 for x in r['events']))
    def test_partial_and_paused(self):
        self.assertFalse(gsi.summarize(snapshots()[2:],anchors())['complete'])
        self.assertFalse(gsi.summarize(snapshots()[:-1],anchors())['complete'])
        self.assertFalse(gsi.summarize(snapshots(),anchors(),True)['events'])
        bad=anchors();bad[5]=(bad[5][0],bad[5][1]-4)
        self.assertFalse(gsi.summarize(snapshots(),bad)['events'])
    def test_no_kills_from_deaths_assists_or_reset(self):
        ss=[gsi.parse(payload(k=k,d=i,a=i,clock=i-1,state=gsi.POST if i==5 else gsi.PLAY),100+i+.2) for i,k in enumerate([0,0,0,2,0,0])]
        r=gsi.summarize(ss,anchors());self.assertFalse(r['complete']);self.assertEqual([x['count'] for x in r['events']],[2])
    def test_gap_and_match_switch(self):
        ss=snapshots();ss[5]=gsi.parse(payload(1,clock=4,match='333'),105.2)
        self.assertFalse(gsi.summarize(ss,anchors())['complete'])
        self.assertFalse(gsi.summarize([ss[0],ss[-1]],anchors())['complete'])
    def test_hp_recovery_not_respawn(self):
        from dataclasses import replace
        row=gsi.parse(payload(),100)
        rows=[(float(i),replace(row,at=100+i,hp=h)) for i,h in enumerate([80,12,10,25,55,61])]
        hits=gsi.health_events(rows);self.assertEqual(hits,[{'low_at':1.0,'recovered_at':4.0,'min_hp':10}]);self.assertEqual(len(gsi.health_clips({'hp_events':hits},25)),1)
        self.assertEqual(gsi.health_events([(t,replace(s,deaths=int(t>=3))) for t,s in rows]),[])
        self.assertEqual(gsi.health_events([(t,replace(s,alive=t!=3)) for t,s in rows]),[])
        self.assertEqual(gsi.health_events([(t,replace(s,hero=3 if t>=3 else 74)) for t,s in rows]),[])
        self.assertEqual(gsi.health_events([(t+(5 if t>=3 else 0),s) for t,s in rows]),[])
    def test_http_token_and_limits(self):
        received=[];server=gsi.Receiver('a'*64,received.append,0);server.start()
        url=f'http://127.0.0.1:{server.port}/gsi'
        def post(data):
            with urllib.request.urlopen(urllib.request.Request(url,data=data),timeout=3) as r:return r.status
        try:
            self.assertEqual(post(json.dumps(payload()).encode()),200);self.assertEqual(len(received),1)
            x=payload();x['auth']['token']='bad'
            with self.assertRaises(urllib.error.HTTPError) as e:post(json.dumps(x).encode())
            self.assertEqual(e.exception.code,403);self.assertEqual(len(received),1)
            # The receiver rejects oversized requests before reading the body.
            # Sending the entire body concurrently with server close can reset TCP
            # on Windows, hiding the HTTP status. Verify the header-only rejection.
            conn=http.client.HTTPConnection('127.0.0.1', server.port, timeout=3)
            try:
                conn.putrequest('POST','/gsi')
                conn.putheader('Content-Length',str(gsi.MAX_BODY+1))
                conn.endheaders()
                response=conn.getresponse()
                self.assertEqual(response.status,413)
                response.read()
                self.assertEqual(len(received),1)
            finally:conn.close()
            # A rejected request must not interrupt subsequent valid updates.
            self.assertEqual(post(json.dumps(payload()).encode()),200)
            self.assertEqual(len(received),2)
        finally:server.close();server.thread.join(3)
        self.assertFalse(server.thread.is_alive())
    def test_token_config(self):
        with tempfile.TemporaryDirectory() as d:
            t=gsi.local_token(d);self.assertEqual(len(t),64);self.assertEqual(gsi.local_token(d),t)
            cfg=gsi.config(t);self.assertIn('127.0.0.1:53041/gsi',cfg);self.assertIn(t,cfg)
    def test_identity_binding(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'match.mkv';p.write_bytes(b'fake fixture');r=gsi.summarize(snapshots(),anchors());gsi.save(d,p,r)
            self.assertEqual(len(gsi.load(d,fingerprint(p),31)['events']),2)
            self.assertIsNone(gsi.load(d,fingerprint(p),80));old=fingerprint(p);p.write_bytes(b'changed file');self.assertIsNone(gsi.load(d,fingerprint(p),31))
            with self.assertRaises(ValueError):gsi.save(d,p,r,expected_identity=old)
    def test_worker_prefers_complete(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            p=Path(d)/'match.mkv';p.write_bytes(b'fake fixture');gsi.save(d,p,gsi.summarize(snapshots(),anchors()))
            m=core.Media(str(p),31,1920,1080,[]);job={'kind':'analyze','mode':'ocr','media':asdict(m),'identity':fingerprint(p),'prefs':{'personalize':False},'cache':False}
            with patch('pulseclip.playerkills.discover',side_effect=AssertionError('OCR must not run')):
                r=studio_worker.execute(job,None,lambda *a:None,lambda *a:None)
            self.assertEqual(r['source'],'Dota GSI + OBS');self.assertEqual(sum(c['score_details']['player_kills'] for c in r['clips']),2)
    def test_no_journal_explicit(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            p=Path(d)/'x.mkv';p.write_bytes(b'x');m=core.Media(str(p),31,1920,1080,[])
            with self.assertRaisesRegex(ValueError,'нет синхронизированного'):
                studio_worker.execute({'kind':'analyze','mode':'gsi','media':asdict(m),'identity':fingerprint(p),'prefs':{'personalize':False}},None,lambda *a:None,lambda *a:None)
    def test_prefs(self):self.assertEqual(studio_prefs.validate({'mode':'gsi'})['mode'],'gsi')

class ObsTests(unittest.TestCase):
    def test_protocol(self):
        messages=[{'op':0,'d':{'authentication':{'salt':'salt','challenge':'challenge'}}},{'op':2,'d':{}}];sent=[];events=[]
        class WS:
            def send(self,s):
                x=json.loads(s);sent.append(x)
                if x['op']==6:messages.extend([{'op':5,'d':{'eventType':'RecordStateChanged'}},{'op':7,'d':{'requestId':x['d']['requestId'],'requestStatus':{'result':True},'responseData':{'outputActive':True,'outputDuration':123}}}])
            def recv(self):return json.dumps(messages.pop(0))
        client=gsi_obs.Client(WS(),'secret',events.append);status,_,_=client.status();self.assertEqual(status['outputDuration'],123)
        self.assertEqual(sent[0]['d']['eventSubscriptions'],64);self.assertEqual(sent[0]['d']['authentication'],gsi_obs.auth_response('secret','salt','challenge'));self.assertNotIn('secret',json.dumps(sent));self.assertEqual(sent[1]['d']['requestType'],'GetRecordStatus');self.assertEqual(len(events),1)
    def test_capture_path_and_pause(self):
        cap=gsi_obs.Capture();start={'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_STARTED'}}
        with tempfile.TemporaryDirectory() as d:
            end={'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_STOPPED','outputPath':str(Path(d)/'match.mkv')}}
            cap.event(start);cap.poll({'outputActive':True,'outputDuration':500},100,.1);cap.accept(snapshots()[0]);cap.event(end)
            self.assertEqual(len(cap.take()),1)
            cap.event(start);cap.poll({'outputActive':True,'outputDuration':500,'outputPaused':True},100,.1);cap.event(end);self.assertEqual(cap.take(),[])
            cap.poll({'outputActive':True,'outputDuration':9000},100,.1);cap.event(end);self.assertEqual(cap.take(),[])
            cap.event(start);cap.poll({'outputActive':True,'outputDuration':500},100,.1);cap.event({'eventType':'RecordFileChanged'});cap.event(end);self.assertEqual(cap.take(),[])
    def test_loopback_obs_and_http_to_saved_journal(self):
        # Real local sockets, simulated OBS server: no live OBS or Dota needed.
        from websockets.sync.server import serve
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'fake-record.mkv';path.write_bytes(b'synthetic media identity')
            recording=threading.Event();stopping=threading.Event();started=threading.Event();done=threading.Event();times=[]
            def send(ws,op,d):ws.send(json.dumps({'op':op,'d':d}))
            def handler(ws):
                try:
                    send(ws,0,{'rpcVersion':1,'authentication':{'salt':'salt','challenge':'challenge'}})
                    ident=json.loads(ws.recv(timeout=3));self.assertEqual(ident['d']['authentication'],gsi_obs.auth_response('test','salt','challenge'));send(ws,2,{'negotiatedRpcVersion':1})
                    sent_start=False;sent_stop=False
                    while not done.is_set():
                        req=json.loads(ws.recv(timeout=3));self.assertEqual(req['d']['requestType'],'GetRecordStatus')
                        active=recording.is_set() and not stopping.is_set()
                        if active and not sent_start:
                            times.append(time.monotonic());sent_start=True;send(ws,5,{'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_STARTED'}});started.set()
                        if stopping.is_set() and sent_start and not sent_stop:
                            sent_stop=True;send(ws,5,{'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_STOPPED','outputPath':str(path)}})
                        send(ws,7,{'requestId':req['d']['requestId'],'requestStatus':{'result':True},'responseData':{'outputActive':active,'outputPaused':False,'outputDuration':int((time.monotonic()-times[0])*1000) if active else 0}})
                except Exception:
                    if not done.is_set():raise
            with serve(handler,'127.0.0.1',0) as server:
                th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
                bridge=gsi_obs.Bridge(d,'a'*64,'test',server.socket.getsockname()[1],gsi_port=0)
                try:
                    deadline=time.monotonic()+5
                    while not bridge.status()['obs'] and time.monotonic()<deadline:time.sleep(.03)
                    self.assertTrue(bridge.status()['obs']);recording.set();self.assertTrue(started.wait(3));time.sleep(.65)
                    url=f'http://127.0.0.1:{bridge.receiver.port}/gsi'
                    for i,k in enumerate([0,0,1,1,2,2]):
                        s=gsi.PRE if i==0 else gsi.POST if i==5 else gsi.PLAY
                        data=json.dumps(payload(k=k,clock=i-1,state=s)).encode()
                        with urllib.request.urlopen(urllib.request.Request(url,data=data),timeout=2) as r:self.assertEqual(r.status,200)
                        time.sleep(.65)
                    stopping.set();deadline=time.monotonic()+5
                    while not bridge.status()['saved'] and time.monotonic()<deadline:time.sleep(.05)
                    self.assertEqual(bridge.status()['saved'],1)
                    summary=json.loads(gsi.journal_path(d,fingerprint(path)).read_text(encoding='utf-8'));self.assertTrue(summary['complete']);self.assertEqual(len(summary['events']),2)
                    self.assertGreater(summary['events'][1]['time'],summary['events'][0]['time']);self.assertNotIn('123456789',json.dumps(summary))
                finally:
                    done.set();bridge.close();bridge.thread.join(4);bridge.receiver.thread.join(3);server.shutdown();th.join(2)
    def test_disconnect_no_path(self):
        cap=gsi_obs.Capture();cap.event({'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_STARTED'}});cap.disconnected('test');self.assertFalse(cap.active);self.assertEqual(cap.take(),[])

if __name__=='__main__':unittest.main()
