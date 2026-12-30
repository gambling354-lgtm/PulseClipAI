import os,tempfile,threading,time,unittest,json,math,sys,random
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,ranking,reactions,review,storage,speech_worker,editing,soundmatch

FAKE_WHISPER = '''
from types import SimpleNamespace as S
import time,os
class WhisperModel:
    def __init__(self,model,device,compute_type):
        if os.environ.get("PULSE_TEST_SLOW"):time.sleep(20)
        if device=="cuda":raise RuntimeError("artificial CUDA incompatibility")
    def transcribe(self,wav,language,vad_filter,word_timestamps):
        assert language=="ru"
        def stream():
            yield S(start=.1,end=.8,text="Офигеть",words=[S(start=.1,end=.8,word="Офигеть")])
            time.sleep(.65)
            yield S(start=1,end=1.5,text="Как я выжил",words=[])
            time.sleep(.25)
        return stream(),S(duration=2.)
'''

class SpeechTests(unittest.TestCase):
    def make_media(self,root):
        p=root/"sample.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-f","lavfi","-i","sine=frequency=300:duration=2","-c:v","libx264","-c:a","aac",str(p)))
        return core.probe(str(p))
    def test_worker_progress_and_cpu_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"faster_whisper.py").write_text(FAKE_WHISPER,encoding="utf-8")
            m=self.make_media(root);progress=[];logs=[]
            with patch.dict(os.environ,{"PYTHONPATH":str(root)+os.pathsep+os.environ.get("PYTHONPATH","")}):
                rows=core.speech_segments(m,0,"tiny","cuda",None,progress.append,logs.append,"ru")
            self.assertEqual(len(rows),2)
            self.assertTrue(any("CPU" in l for l in logs))
            self.assertTrue(any(.1<p<1 for p in progress),progress)
            self.assertEqual(progress[-1],1)
            self.assertEqual(rows[0]["text"],"Офигеть")
    def test_worker_cancel_loading(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"faster_whisper.py").write_text(FAKE_WHISPER,encoding="utf-8")
            m=self.make_media(root);stop=threading.Event()
            timer=threading.Timer(.7,stop.set);timer.start()
            start=time.monotonic()
            try:
                with patch.dict(os.environ,{"PYTHONPATH":str(root),"PULSE_TEST_SLOW":"1"}):
                    with self.assertRaises(core.Cancelled):core.speech_segments(m,0,"tiny","cpu",stop,lambda p:None,lambda s:None,"ru")
            finally:timer.cancel()
            self.assertLess(time.monotonic()-start,5)
    def test_speech_only_highlight_and_trace(self):
        m=core.Media("unused",40,320,180,[{"index":0}])
        rows=[{"start":21,"end":22,"text":"Офигеть, как я выжил!"}]
        trace={}
        with patch.object(core,"motion_levels",return_value=[0]*40),patch.object(core,"audio_levels",return_value=[0]*40),patch.object(core,"speech_segments",return_value=rows):
            clips=core.analyze(m,None,0,count=3,length=10,use_speech=True,trace=trace.update)
        self.assertEqual(len(clips),1)
        self.assertEqual(clips[0].category,"Реакция / юмор?")
        self.assertTrue(any("Удивление" in s for s in clips[0].reasons))
        self.assertEqual(trace["speech"][0]["text"],rows[0]["text"])
    def test_sanitize_and_search(self):
        rows=[{"start":-2,"end":1,"text":"  Ничего себе!  "},{"start":2,"end":3,"text":"обычная речь"},{"start":float("nan"),"end":4,"text":"bad"},{"start":4,"end":100,"text":"LOL","words":[{"start":4,"end":99,"word":"LOL"}]}]
        out=reactions.sanitize_segments(rows,5)
        self.assertEqual(len(out),3);self.assertEqual(out[0]["start"],0);self.assertEqual(out[-1]["end"],5)
        self.assertEqual(out[-1]["words"][0]["end"],5)
        self.assertEqual(len(reactions.search(out,"себе",True)),1)
        self.assertEqual(len(reactions.search(out,"",True)),2)
        self.assertIsNone(reactions.classify("пололка"))
    def test_reaction_dedupe(self):
        rows=[{"start":1,"end":2,"text":"вот это"},{"start":2,"end":3,"text":"ахах"},{"start":10,"end":11,"text":"не может быть"}]
        hits=reactions.candidates(rows,[0]*20,20)
        self.assertEqual(len(hits),2);self.assertEqual(hits[0]["label"],"Смех / экспрессивная реплика")
    def test_transcript_srt(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"all.srt"
            editing.write_srt(path,[{"start":11,"end":12,"text":"Ничего себе"}],0,15,False)
            self.assertIn("00:00:11,000",path.read_text(encoding="utf-8-sig"))
            self.assertIn("Ничего себе",path.read_text(encoding="utf-8-sig"))

class ReliabilityTests(unittest.TestCase):
    def test_match_vectorized_equivalent(self):
        r=random.Random(44)
        def x():
            a=[r.random() for _ in range(12)];n=math.sqrt(sum(v*v for v in a));return [v/n for v in a]
        ref=[x() for _ in range(16)];src=[x() for _ in range(4100)]
        src[2044:2060]=ref;src[4070:4086]=ref
        actual=soundmatch.match_frames(src,ref)
        with patch.object(soundmatch,"_np",None):expected=soundmatch.match_frames(src,ref)
        self.assertEqual(actual,expected);self.assertEqual(len(expected),2)
    def test_decoder_closes_stdout_but_hangs(self):
        # The child has ended its data stream, not its process.
        t=time.monotonic()
        with self.assertRaises(core.MediaError):
            list(core.pipe_blocks([sys.executable,"-c","import os,time;os.close(1);time.sleep(20)"],8,inactivity=.3))
        self.assertLess(time.monotonic()-t,3)

class LengthTests(unittest.TestCase):
    def test_strict_length(self):
        rows=[(1,i,1,1,1) for i in range(100)]
        for t in (0,10,50,99):
            a,b=ranking.choose_bounds(t,45,100,rows,True,30)
            self.assertLessEqual(b-a,30.000001);self.assertTrue(a<=t<=b)
    def test_clip_budget_optimal(self):
        big=core.Clip(0,40,90,[])
        small=core.Clip(50,80,70,[])
        small2=core.Clip(90,120,70,[])
        self.assertEqual(review.montage_selection([big,small2,small],60),[small,small2])
        self.assertEqual(review.montage_selection([big],30),[])
    def test_no_trim_and_favorite(self):
        a=core.Clip(0,30,50,[],favorite=True);b=core.Clip(30,60,70,[])
        self.assertEqual(review.montage_selection([b,a],30),[a])
        self.assertEqual(review.montage_selection([b,a],0),[a,b])
    def test_config_language_budget(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            storage.save_settings({"speech_language":"xx","max_clip":"30","montage_budget":"-1"})
            cfg=storage.settings()
            self.assertEqual(cfg["speech_language"],"auto");self.assertEqual(cfg["max_clip"],"30");self.assertEqual(cfg["montage_budget"],"0")
            self.assertFalse(cfg["save_transcript"])

if __name__=="__main__":unittest.main()
