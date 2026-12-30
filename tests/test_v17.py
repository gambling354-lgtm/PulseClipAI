import math, shutil, tempfile, unittest, wave, threading
from pathlib import Path
from unittest.mock import patch
from pulseclip import crosstalk,core,audioscan,storage
from pulseclip.cache import FeatureCache
np=crosstalk.np

@unittest.skipUnless(crosstalk.available(),"NumPy required for optional duplicate waveform analysis")
class WaveformTests(unittest.TestCase):
    def setUp(self):
        self.r=np.random.default_rng(42)
        self.game=self.r.integers(-10000,10000,9920,dtype=np.int16)
    def test_scaled_delayed_copy_and_polarity(self):
        for gain in (.4,-.7):
            mic=np.rint(self.game[600:8600]*gain).astype(np.int16)
            cleaned,conf,lag=crosstalk.measure(self.game,mic)
            self.assertGreater(conf,.99);self.assertEqual(lag,360)
            self.assertLess(float(np.std(cleaned)),2)
    def test_real_independent_overlay_preserved(self):
        voice=self.r.integers(-1000,1000,8000,dtype=np.int16)
        mic=(self.game[960:8960]//2+voice).astype(np.int16)
        cleaned,conf,lag=crosstalk.measure(self.game,mic)
        self.assertGreater(conf,.9)
        self.assertGreater(np.corrcoef(voice,cleaned)[0,1],.99)
        independent=self.r.integers(-6000,6000,8000,dtype=np.int16)
        same,conf,lag=crosstalk.measure(self.game,independent)
        self.assertTrue(np.array_equal(same,independent));self.assertEqual(conf,0)
    def test_ambiguous_tones_and_short_block(self):
        x=np.rint(5000*np.sin(np.arange(9920)*2*np.pi*400/8000)).astype(np.int16)
        y=x[960:8960]
        self.assertTrue(np.array_equal(crosstalk.measure(x,y)[0],y))
        self.assertEqual(crosstalk.measure(x[:100],y[:100])[1],0)
    def test_stream_block_alignment(self):
        x=self.r.integers(-12000,12000,24000,dtype=np.int16)
        y=np.r_[np.zeros(400,dtype=np.int16),x[:-400]//2]
        stream=crosstalk.Stream()
        self.assertIsNone(stream.push(x[:8000],y[:8000]))
        blocks=[stream.push(x[8000:16000],y[8000:16000]),stream.push(x[16000:],y[16000:]),stream.finish()]
        self.assertTrue(all(b[1]>.99 for b in blocks))
        self.assertTrue(all(np.std(b[0])<2 for b in blocks))
        self.assertIsNone(stream.finish())

@unittest.skipUnless(crosstalk.available() and shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg and NumPy required")
class RealGuard(unittest.TestCase):
    def test_mkv_analysis_cache_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);rng=np.random.default_rng(721)
            rate=8000;n=rate*18
            game=np.zeros(n,dtype=np.int16)
            game[rate*3:rate*5]=rng.integers(-14000,14000,rate*2,dtype=np.int16)
            mic=np.r_[np.zeros(320,dtype=np.int16),game[:-320]//2]
            # In another part of the track the mic really contains an independent event.
            mic[rate*11:rate*12+rate//2]=rng.integers(-15000,15000,rate*3//2,dtype=np.int16)
            def wav(path,x):
                with wave.open(str(path),"wb") as w:w.setparams((1,2,rate,0,"NONE","not compressed"));w.writeframes(x.astype("<i2").tobytes())
            wav(root/"game.wav",game);wav(root/"mic.wav",mic)
            src=root/"test.mkv"
            core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=18","-i",root/"game.wav","-i",root/"mic.wav","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",src))
            m=core.probe(src);cache=FeatureCache(root/"cache",src)
            raw,env,corrected=audioscan.cached_scan(m,[0,1],1,cache,guard=True)
            self.assertGreater(raw[1][3],-35);self.assertLess(corrected["levels"][3],-65)
            self.assertAlmostEqual(raw[1][11],corrected["levels"][11],delta=.1)
            self.assertEqual(len(corrected["copy"]),18);self.assertGreaterEqual(sum(x>0 for x in corrected["copy"]),2)
            with patch.object(audioscan,"scan",side_effect=AssertionError):
                self.assertEqual(audioscan.cached_scan(m,[0,1],1,cache,guard=True),(raw,env,corrected))
            before={};after={}
            core.analyze(m,0,1,4,4,detect_episodes=True,fast_audio=True,trace=before.update,cache=cache)
            clips=core.analyze(m,0,1,4,4,detect_episodes=True,fast_audio=True,guard_crosstalk=True,trace=after.update,cache=cache)
            self.assertGreater(before["mic"][3],.5);self.assertLess(after["mic"][3],.1)
            self.assertGreater(after["mic"][11],.5)
            self.assertTrue(any(10<=h["time"]<13 for h in after["acoustic"]))
            self.assertFalse(any(2<=h["time"]<6 for h in after["acoustic"]))
            self.assertTrue(any(c.score_details.get("duplicate_game_audio_seconds",0)>0 for c in clips))
            self.assertTrue(any(c.score_details.get("acoustic_points",0)>0 for c in clips))
            event=threading.Event();event.set()
            with self.assertRaises(core.Cancelled):audioscan.cached_scan(m,[0,1],1,cache,event,guard=True)

class Fallback(unittest.TestCase):
    def test_no_numpy_and_preferences(self):
        with patch.object(crosstalk,"np",None):
            self.assertFalse(crosstalk.available())
            self.assertEqual(crosstalk.measure([1],[2]),([2],0.,0))
        m=core.Media("unused",5,320,180,[{},{}])
        with patch.object(audioscan,"cached_scan",return_value=({0:[-80.]*5,1:[-80.]*5},[-80.]*40,None)),patch.object(core,"motion_levels",return_value=[0.]*5):
            logs=[];self.assertEqual(core.analyze(m,0,1,guard_crosstalk=True,fast_audio=True,log=logs.append),[])
            self.assertTrue(any("недоступна" in l for l in logs))
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            self.assertTrue(storage.settings()["guard_crosstalk"])
            storage.save_settings({"guard_crosstalk":False})
            self.assertFalse(storage.settings()["guard_crosstalk"])

class SpeechTiming(unittest.TestCase):
    def test_phrase_anchor_not_segment_midpoint(self):
        from pulseclip import reactions
        rows=[{"start":0,"end":20,"text":"обычная речь ничего себе потом ха-ха","words":[
            {"start":1,"end":2,"word":"обычная"},{"start":2,"end":3,"word":"речь"},
            {"start":5,"end":5.4,"word":"ничего"},{"start":5.4,"end":5.8,"word":"себе"},
            {"start":15,"end":15.5,"word":"потом"},{"start":17,"end":17.4,"word":"ха-ха"}]}]
        hits=reactions.candidates(rows,[0]*20,20)
        self.assertEqual(len(hits),2);self.assertAlmostEqual(hits[0]["time"],5.4);self.assertAlmostEqual(hits[1]["time"],17.2)
        self.assertTrue(all(h["timing"]=="words" for h in hits))
        rows[0]["words"]=[];hits=reactions.candidates(rows,[0]*20,20)
        self.assertEqual(hits[0]["time"],10);self.assertEqual(hits[0]["timing"],"segment")
    def test_real_analysis_uses_precise_anchor(self):
        m=core.Media("unused",24,320,180,[{}])
        utterance={"start":0,"end":22,"text":"обычный разговор ничего себе","words":[{"start":19,"end":19.3,"word":"ничего"},{"start":19.3,"end":19.6,"word":"себе"}]}
        with patch.object(core,"audio_levels",return_value=[-70.]*24),patch.object(core,"motion_levels",return_value=[0.]*24),patch.object(core,"speech_segments",return_value=[utterance]):
            clips=core.analyze(m,None,0,count=1,length=6,use_speech=True,ranker="smart",smart_context=True,max_clip=6)
        self.assertEqual(len(clips),1);self.assertAlmostEqual(clips[0].anchor,19.3);self.assertTrue(clips[0].score_details["speech_word_timing"])
        self.assertTrue(clips[0].start<=19<=19.6<=clips[0].end)
    def test_long_transcript_does_not_label_unrelated_clip(self):
        m=core.Media("unused",30,320,180,[{}])
        utterance={"start":0,"end":26,"text":" обычный разговор ничего себе","words":[{"start":2,"end":2.4,"word":" обычный"},{"start":2.4,"end":3,"word":" разговор"},{"start":24,"end":24.4,"word":" ничего"},{"start":24.4,"end":24.8,"word":" себе"}]}
        motion=[0.]*30;motion[2]=40;motion[3]=36
        with patch.object(core,"audio_levels",return_value=[-70.]*30),patch.object(core,"motion_levels",return_value=motion),patch.object(core,"speech_segments",return_value=[utterance]):
            clips=core.analyze(m,None,0,count=3,length=5,use_speech=True,ranker="smart",adaptive=False)
        early=next(c for c in clips if c.start<=2<=c.end)
        self.assertNotIn("ничего себе",early.transcript);self.assertEqual(early.score_details["speech_points"],0)
        self.assertNotEqual(early.category,"Реакция / юмор?")
