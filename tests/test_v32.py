import os, tempfile, time, unittest, wave
from pathlib import Path
import numpy as np
from pulseclip import core, voice_reactions as vr, studio_prefs, reactions
from pulseclip.embedded_player import EmbeddedSession

def signal(sec=40):
    rng=np.random.default_rng(42);t=np.arange(vr.RATE*sec)/vr.RATE
    x=rng.normal(0,.001,len(t))
    for a,b,amp,f in [(1,5,.035,125),(10,10.3,.22,180),(10.5,10.8,.22,225),(11,11.3,.22,190),(11.5,11.8,.22,240),(21,23,.25,180)]:
        m=(t>=a)&(t<b);y=t[m];x[m]+=amp*(np.sin(2*np.pi*f*y)+.45*np.sin(2*np.pi*f*3*y)+.15*np.sin(2*np.pi*f*5*y))
    m=(t>30)&(t<30.7);x[m]+=rng.normal(0,.25,m.sum())
    return (x*32768).clip(-32768,32767).astype("<i2")

class FakePlayer:
    instances=[]
    def __init__(self,handle,source,start,end):
        self.at=start;self.paused=False;self.seek_calls=[];self.__class__.instances.append(self)
    def play(self):pass
    def state(self):return 4 if self.paused else 3
    def time(self):
        if not self.paused:self.at+=.02
        return self.at
    def pause(self,v):self.paused=v
    def seek(self,t):self.seek_calls.append(t);self.at=t
    def volume(self,v):pass
    def close(self):pass

class Tests(unittest.TestCase):
    def test_seek_from_selected_position_and_pause(self):
        s=EmbeddedSession(1,"synthetic",10,70,position=37,backend=FakePlayer)
        try:
            self.assertEqual(s.events.get(timeout=2)[0],"started")
            p=FakePlayer.instances[-1];self.assertGreaterEqual(p.at,37)
            s.toggle();time.sleep(.12);s.seek(42);time.sleep(.15)
            self.assertTrue(p.paused);self.assertEqual(p.seek_calls[-1],42)
            self.assertEqual(s.last_time,42)
            s.seek(37);time.sleep(.15);self.assertEqual(s.last_time,37)
            s.toggle();time.sleep(.15);self.assertGreater(s.last_time,37)
            s.seek(-1);time.sleep(.15);self.assertEqual(p.seek_calls[-1],10)
        finally:s.stop();self.assertTrue(s.done.wait(3))
    def test_rapid_scrub_latest_wins(self):
        s=EmbeddedSession(1,"fake",0,200,backend=FakePlayer)
        try:
            s.events.get(timeout=2)
            for i in range(20):s.seek(i+20)
            time.sleep(.2)
            self.assertEqual(FakePlayer.instances[-1].seek_calls[-1],39)
            self.assertGreaterEqual(s.last_time,39)
        finally:s.stop();s.done.wait(2)
    def test_voice_signal_and_noise(self):
        rows=vr.features(signal());hits=vr.detect(rows,40)
        self.assertEqual(len(hits),2,hits);self.assertIn("Смех",hits[0]["label"])
        self.assertTrue(20<hits[1]["time"]<24)
        mixed=vr.detect(rows,40,mixed=True);self.assertEqual(len(mixed),1)
        self.assertEqual(vr.detect(vr.features(np.zeros(8000,dtype=np.int16)),1),[])
    def test_ffmpeg_two_track_scan(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);src=base/"audio.mkv"
            for name,data in [("mic",signal()),("game",np.zeros(vr.RATE*40,dtype="<i2"))]:
                with wave.open(str(base/(name+".wav")),"wb") as w:
                    w.setnchannels(1);w.setsampwidth(2);w.setframerate(vr.RATE);w.writeframes(data.tobytes())
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=size=160x90:rate=1:duration=40","-i",base/"game.wav","-i",base/"mic.wav","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",src),None)
            m=core.probe(src)
            c=vr.analyze(m,0,1,None,lambda *a:None,lambda s:None,None,studio_prefs.DEFAULTS)
            self.assertEqual(len(c),2,c);self.assertTrue(all(x.score_details["voice_role"]=="Микрофон" for x in c))
            self.assertLess(c[0].start,10);self.assertGreater(c[0].end,11.8)
    def test_preserve_kills_and_standalone(self):
        kill=core.Clip(0,20,99,["KDA"],score_details={"player_kills":2})
        c=lambda a,b,t:core.Clip(a,b,85,["Микрофон","Реплика"],score_details={"voice_start":t,"voice_end":t+1})
        out=vr.merge([kill],[c(5,18,10),c(40,70,50)])
        self.assertEqual(len(out),2);self.assertIs(out[0],kill)
        self.assertEqual((kill.start,kill.end,kill.score_details["player_kills"]),(0,20,2))
        self.assertTrue(kill.score_details["has_voice_reaction"])
    def test_studio_cursor_and_skips(self):
        try:from pulseclip.studio import Studio
        except ImportError:self.skipTest("Tk unavailable")
        from types import SimpleNamespace
        class Var:
            def __init__(self,x):self.x=x
            def get(self):return self.x
            def set(self,v):self.x=v
        app=Studio.__new__(Studio)
        app.media=SimpleNamespace(duration=3900);app.job=None;app.full_preview=Var(False)
        app.selected=lambda:0;app.bounds=lambda:(1200.,1240.)
        app.at=Var("1210");app.embedded=None;app.scrubbing=False
        positions=[];app.set_slider=positions.append;app.schedule_preview=lambda t:None
        app.seek_slider=SimpleNamespace(winfo_width=lambda:416)
        app.scrub_press(SimpleNamespace(x=208))
        app.scrub_release(SimpleNamespace(x=208))
        self.assertAlmostEqual(app.safe_at(),1220)
        app.skip(5);self.assertAlmostEqual(app.safe_at(),1225)
        app.skip(-5);self.assertAlmostEqual(app.safe_at(),1220)
        app.skip(-100);self.assertEqual(app.safe_at(),1200)
        app.skip(100);self.assertAlmostEqual(app.safe_at(),1239.95)
        app.full_preview.set(True);app.seek_to(2000);self.assertEqual(app.safe_at(),2000)
    def test_phrase_and_mode(self):
        self.assertIsNotNone(reactions.classify("Да как так!"))
        self.assertEqual(studio_prefs.validate({"mode":"voice_hybrid"})["mode"],"voice_hybrid")
        self.assertEqual(studio_prefs.validate({"mode":"reactions"})["mode"],"reactions")
if __name__=="__main__":unittest.main()
