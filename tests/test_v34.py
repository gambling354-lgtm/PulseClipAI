import os,tempfile,unittest,threading,math,json,queue,time
from pathlib import Path
from unittest.mock import patch
from dataclasses import asdict
import numpy as np
from pulseclip import core,storage,studio_worker,studio_batch,studio_prefs,neural_audio,mix_preview,target_track,framing
from pulseclip.cache import fingerprint
from pulseclip.embedded_player import EmbeddedSession

class Tests(unittest.TestCase):
    def test_prefs(self):
        c=studio_prefs.validate(dict(game_gain=0,mic_gain=200,neural_audio=True,game_profile="generic",audio_profile="duck"))
        self.assertEqual((c["game_gain"],c["mic_gain"],c["game_profile"]),(0,200,"generic"));self.assertTrue(c["neural_audio"])
        self.assertEqual(studio_prefs.validate({"game_gain":201})["game_gain"],75)
    def test_learned_ranker(self):
        from pulseclip import preference_model
        rows=[]
        for i in range(8):
            rows.append(core.Clip(i*20,i*20+5,70,[],rating=1,score_details={"voice_reaction":True,"voice_role":"Микрофон"}))
            rows.append(core.Clip(i*20+6,i*20+13,70,[],rating=-1,score_details={"combat_points":12}))
        self.assertIsNone(preference_model.train([("a",rows[:4])]))
        model=preference_model.train([("a",rows)])
        self.assertEqual(model["samples"],16)
        voice=core.Clip(0,5,70,[],score_details={"voice_reaction":True,"voice_role":"Микрофон"})
        fight=core.Clip(0,5,70,[],score_details={"combat_points":12})
        kill=core.Clip(0,5,98,[],score_details={"player_kills":1})
        preference_model.apply([voice,fight,kill],model)
        self.assertGreater(voice.score,fight.score);self.assertEqual(kill.score,98)
        self.assertTrue(all(58<=c.score<=82 for c in (voice,fight)))
    def test_ast_labels_not_emotions(self):
        hits=neural_audio.decode([{"time":8,"labels":{"Laughter":.8,"Screaming":.2}},{"time":19,"labels":{"Speech":.9}}],30)
        self.assertEqual(len(hits),1);self.assertEqual(hits[0]["label"],"Смех (AST)")
        self.assertEqual(neural_audio.choose([{"time":3,"strength":.9},{"time":5,"strength":.8},{"time":15,"strength":.7}],30),[3,15])
    def test_queue_isolated_errors_and_cancel(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            a=Path(d)/"a.mkv";b=Path(d)/"b.mkv";a.write_bytes(b"a");b.write_bytes(b"b")
            def execute(job,stop,progress,log):
                if job["kind"]=="load":
                    p=job["path"]
                    if Path(p).resolve()==a.resolve():raise RuntimeError("bad")
                    return {"identity":fingerprint(p),"media":asdict(core.Media(p,10,1920,1080,[])),"roles":{}}
                return {"clips":[{}],"note":""}
            out=studio_batch.run([a,b,a],{},None,lambda *x:None,lambda x:None,execute)
            self.assertEqual((out["finished"],out["total"],out["clips"]),(1,2,1))
            self.assertEqual({r["state"] for r in studio_batch.rows()},{"done","failed"})
            stop=threading.Event()
            def cancelled(job,*args):
                stop.set();raise core.Cancelled()
            with self.assertRaises(core.Cancelled):studio_batch.run([a,b],{},stop,lambda *x:None,lambda x:None,cancelled)
            self.assertEqual({r["state"] for r in studio_batch.rows()},{"queued","cancelled"})
    def test_tracking_moving_patch_and_loss(self):
        rng=np.random.default_rng(42);patch_img=rng.integers(10,255,(11,11,3),dtype=np.uint8)
        frames=[]
        for x in (45,51,57,63,69,75):
            frame=np.full((108,192,3),40,dtype=np.uint8);frame[45:56,x-5:x+6]=patch_img;frames.append(frame.tobytes())
        frames.extend([np.full((108,192,3),20,dtype=np.uint8).tobytes()]*3)
        points,coverage=target_track.path(frames,(45/191,50/107))
        self.assertGreater(points[5][1],points[0][1]+.10);self.assertEqual(coverage,6/9)
        self.assertLess(abs(points[-1][1]-75/191),.01)
        c=core.Clip(10,20,90,[],framing={"layout":"follow","target":[.4,.5],"target_start":10})
        self.assertEqual(framing.tracking_target(c),(.4,.5));c.start=11;self.assertIsNone(framing.tracking_target(c))
    def test_offset_session(self):
        calls=[]
        class Back:
            def __init__(self,h,s,a,b):calls.append(("init",a,b));self.at=a
            def play(self):pass
            def volume(self,v):pass
            def time(self):return self.at
            def state(self):return 3
            def seek(self,t):calls.append(("seek",t));self.at=t
            def pause(self,v):pass
            def close(self):pass
        sess=EmbeddedSession(1,"proxy",100,110,position=103,offset=100,backend=Back)
        try:
            sess.seek(107);deadline=time.monotonic()+2
            while ("seek",7) not in calls and time.monotonic()<deadline:time.sleep(.03)
            self.assertIn(("init",3,10),calls);self.assertIn(("seek",7),calls);self.assertGreaterEqual(sess.last_time,100)
        finally:sess.stop();sess.done.wait(2)
    def test_real_proxy_and_cover(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/"test.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","testsrc2=size=320x180:rate=30","-f","lavfi","-i","sine=frequency=440:sample_rate=48000","-f","lavfi","-i","sine=frequency=880:sample_rate=48000","-t",4,"-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-threads","2","-c:a","aac",source))
            m=core.probe(source);cfg=studio_prefs.validate({})
            out=mix_preview.render(m,1,3,0,1,cfg,root/"proxy",None,lambda *x:None)
            p=core.probe(out);self.assertEqual(len(p.audio),1);self.assertEqual(p.height,480)
            raw=core.run(core.ffmpeg("-i",out,"-vn","-ac","1","-ar",8000,"-f","s16le","pipe:1"))
            x=np.frombuffer(raw,dtype="<i2").astype(float);fft=np.abs(np.fft.rfft(x));freq=np.fft.rfftfreq(len(x),1/8000)
            for f in (440,880):self.assertGreater(fft[np.argmin(abs(freq-f))],np.median(fft)*80)
            self.assertEqual(out,mix_preview.render(m,1,3,0,1,cfg,root/"proxy",None,lambda *x:None))
            zoomed=root/"zoomed.mp4"
            core.export(m,1,1.5,zoomed,layout="crop",audio_track=0,nvenc=False,zoom=1.5,game_gain=.5,quality="fast")
            video=core.probe(zoomed)
            self.assertEqual((video.width,video.height,round(video.fps)),(1080,1920,60))
            dest=root/"cover.png"
            result=studio_worker.execute(dict(kind="cover",media=asdict(m),identity=fingerprint(m.path),clip=asdict(core.Clip(1,3,90,[])),dest=str(dest),time=2,title="Проверка",layout="fit"),None,lambda *x:None,lambda *x:None)
            import struct
            self.assertEqual(struct.unpack(">II",dest.read_bytes()[16:24]),(1080,1920))
            self.assertEqual(result["path"],str(dest))

from pulseclip import playerkills as p
class KdaAutolocateTests(unittest.TestCase):
    def test_scale_and_playhead(self):
        media=core.Media('synthetic.mkv',300,1920,1080,[])
        target=tuple(x*1.35 for x in (.037,.054,.052,.023))
        seen=[]
        def read(media,roi,at,stop=None,**kw):
            seen.append((roi,at))
            return (int(at//60),0,1) if roi==target else None
        with patch.object(p,'read_roi_at',side_effect=read),patch.object(p,'_discover_region') as fallback:
            self.assertEqual(p.discover(media,at=175),target);fallback.assert_not_called()
        self.assertEqual(seen[0][1],175);self.assertEqual(seen[1][1],172)
    def test_consensus_tolerates_one_glitch_but_not_unreliable(self):
        self.assertTrue(p._consistent([(0,0,0),(18,1,1),(2,0,0),(3,1,0)]))
        self.assertFalse(p._consistent([(8,1,0),(1,0,1),(7,0,0),(2,1,0)]))
        self.assertFalse(p._consistent([None,(1,0,0),(1,0,0)]))
    def test_preset_distinct_times(self):
        m=core.Media('synthetic.mkv',.05,1920,1080,[])
        self.assertEqual(p._sample_times(m,2),[0.])
    def test_unreliable_preflight_rejected(self):
        m=core.Media('synthetic.mkv',100,1920,1080,[])
        with patch.object(p,'read_roi_at',side_effect=[(9,8,7),(1,2,3),(8,1,0),(2,1,0),(1,0,0),None,None]):
            self.assertFalse(p.preflight(m,p.DOTA_LEFT_ROI)['ok'])

if __name__=="__main__":unittest.main()
