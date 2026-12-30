import json, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, storage
class Unit(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(core.normalize([0]*20,8),[0]*20)
        self.assertGreater(core.normalize([0]*20+[12],8)[-1],.9)
    def test_bounds(self):
        m=core.Media("x",20,1920,1080,[])
        for a,b in [(-1,5),(5,5),(0,21),(float("nan"),10)]:
            with self.assertRaises(ValueError): core.validate_clip(m,a,b)
        core.validate_clip(m,0,20)
    def test_watcher_stability(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"obs.mkv"; p.write_bytes(b"a")
            w=storage.Watcher(45)
            self.assertEqual(w.scan(d,0),[])
            p.write_bytes(b"ab")
            self.assertEqual(w.scan(d,46),[])
            self.assertEqual(w.scan(d,90),[])
            self.assertEqual(w.scan(d,91),[str(p.resolve())])
            w.mark(str(p.resolve())); self.assertEqual(w.scan(d,150),[])
    def test_history(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"v.mkv"; p.write_bytes(b"x")
            c=core.Clip(0,5,50,["test"])
            storage.remember(str(p),[c]); self.assertEqual(storage.stored(str(p)),[c])
            p.write_bytes(b"xx"); self.assertIsNone(storage.stored(str(p)))
            storage.save_settings({"ocr":True}); self.assertTrue(storage.settings()["ocr"])
    def test_cancel(self):
        ev=threading.Event(); ev.set()
        with self.assertRaises(core.Cancelled): core.run(["never"],ev)
class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.d=Path(cls.tmp.name); cls.path=cls.d/"obs synthetic.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=24","-f","lavfi","-i","aevalsrc=0.02*sin(2*PI*440*t)+0.6*sin(2*PI*440*t)*between(t\\,10\\,12):s=8000:d=24","-f","lavfi","-i","aevalsrc=0.02*sin(2*PI*500*t)+0.7*sin(2*PI*500*t)*between(t\\,10\\,12):s=8000:d=24","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","aac",str(cls.path)))
        cls.m=core.probe(cls.path)
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def test_probe(self):
        self.assertEqual(len(self.m.audio),2); self.assertEqual(self.m.width,320)
    def test_analysis(self):
        clips=core.analyze(self.m,0,1,count=3,length=8)
        self.assertTrue(clips); self.assertLessEqual(clips[0].start,12); self.assertGreaterEqual(clips[0].end,10)
        self.assertIn("Пик громкости микрофона",clips[0].reasons)
    def test_preview(self):
        self.assertTrue(core.preview_png(self.m,10).startswith(b"\x89PNG"))
    def test_export_and_fallback(self):
        p=self.d/"vertical.mp4"; encoder=core.export(self.m,9,10,p,"fit",0,True)
        info=json.loads(core.run([core.binary("ffprobe"),"-v","error","-show_streams","-of","json",str(p)]))
        v=info["streams"][0]; self.assertEqual((v["width"],v["height"],v["r_frame_rate"]),(1080,1920,"60/1"))
        self.assertIn(encoder,["libx264","h264_nvenc"])
        self.assertTrue(any(x["codec_type"]=="audio" for x in info["streams"]))
        with self.assertRaises(ValueError): core.export(self.m,9,10,p)
    def test_ocr_synthetic(self):
        try:
            core.binary("tesseract")
            img=core.run(core.ffmpeg("-f","lavfi","-i","color=c=black:s=1280x720:d=1","-vf","drawtext=text=RAMPAGE:fontcolor=white:fontsize=100:x=(w-tw)/2:y=(h-th)/2","-frames:v","1","-c:v","pgm","-f","image2pipe","pipe:1"))
        except core.MediaError as e: self.skipTest(str(e))
        text=core.DotaOCR.ocr(core.binary("tesseract"),img,None)
        self.assertIn("RAMPAGE",text.upper())
    def test_cancel_export(self):
        p=self.d/"cancel.mp4"; stop=threading.Event()
        with self.assertRaises(core.Cancelled):
            core.export(self.m,0,5,p,"fit",0,False,stop,lambda x,s:stop.set())
        self.assertFalse(p.exists())
        self.assertEqual(list(self.d.glob(".cancel.*.tmp.mp4")),[])
    def test_crop_silent(self):
        p=self.d/"crop.mp4"; core.export(self.m,9,9.5,p,"crop",None,False)
        self.assertEqual(core.probe(p).audio,[])
if __name__=="__main__": unittest.main()
