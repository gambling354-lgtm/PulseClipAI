import os,tempfile,shutil,unittest,random,threading
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,motionguard,storage
from pulseclip.cache import FeatureCache
try:import numpy as np
except ImportError:np=None

@unittest.skipUnless(np is not None,"NumPy required")
class MotionGuard(unittest.TestCase):
    def setUp(self):
        self.r=np.random.default_rng(42);self.a=self.r.integers(30,180,(36,64),dtype=np.uint8)
    def test_pure_camera_and_local_residual(self):
        a=self.a;pan=np.roll(a,3,axis=1)
        p=motionguard.measure(a.tobytes(),pan.tobytes())
        self.assertTrue(p["camera"]);self.assertLess(p["corrected"],p["raw"]*.1)
        local=pan.copy();local[12:22,26:38]=240
        q=motionguard.measure(a.tobytes(),local.tobytes())
        self.assertTrue(q["camera"]);self.assertGreater(q["corrected"],p["corrected"]*3)
        self.assertLess(q["corrected"],q["raw"])
    def test_flash_and_unrelated_frames(self):
        a=self.a;b=a+35
        p=motionguard.measure(a.tobytes(),b.tobytes())
        self.assertTrue(p["flash"]);self.assertLess(p["corrected"],3)
        q=motionguard.measure(a.tobytes(),self.r.integers(20,220,(36,64),dtype=np.uint8).tobytes())
        self.assertFalse(q["camera"]);self.assertEqual(q["corrected"],q["raw"])
    def test_scale_does_not_amplify_residual(self):
        rows=[{"raw":40,"corrected":2,"camera":True,"flash":False},{"raw":20,"corrected":20,"camera":False,"flash":False}]
        self.assertTrue(motionguard.valid(rows,2));self.assertEqual(motionguard.correct(rows)[0],0);self.assertGreater(motionguard.correct(rows)[1],.5)
        self.assertFalse(motionguard.valid([{"raw":2,"corrected":4,"camera":False,"flash":False}],1))
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_real_mkv_pan_and_cached_analysis(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);raw=root/"frames.raw";src=root/"camera.mkv"
            frames=[]
            for i in range(40):
                f=np.roll(self.a,i*2 if i<22 else 44,axis=1).copy()
                if 28<=i<=34:f[12:24,23:41]=240 if i%2 else 20
                frames.append(f.tobytes())
            raw.write_bytes(b"".join(frames))
            core.run(core.ffmpeg("-f","rawvideo","-pix_fmt","gray","-s","64x36","-r","2","-i",raw,"-c:v","ffv1",src))
            m=core.probe(src);cache=FeatureCache(root/"cache",src);trace={}
            c=core.analyze(m,None,None,count=4,length=4,guard_motion=True,cache=cache,trace=trace.update)
            rows=trace["motion_guard"];self.assertGreaterEqual(sum(r["camera"] for r in rows[:11]),9)
            self.assertLess(max(trace["motion"][:11]),.12)
            self.assertGreater(max(trace["motion"][14:18]),.1)
            with patch.object(core,"motion_levels",side_effect=AssertionError):
                self.assertEqual(core.analyze(m,None,None,count=4,length=4,guard_motion=True,cache=cache),c)
            stop=threading.Event();stop.set()
            with self.assertRaises(core.Cancelled):core.analyze(m,None,None,guard_motion=True,stop=stop)

class Fallback(unittest.TestCase):
    def test_no_numpy_uses_original(self):
        m=core.Media("unused",5,320,180,[])
        with patch.object(motionguard,"np",None),patch.object(core,"motion_levels",return_value=[0]*5):
            logs=[];trace={}
            self.assertEqual(core.analyze(m,None,None,guard_motion=True,log=logs.append,trace=trace.update),[])
            self.assertTrue(any("недоступна" in l for l in logs));self.assertNotIn("motion_guard",trace)

    def test_decode_failure_falls_back(self):
        m=core.Media("unused",5,320,180,[])
        with patch.object(motionguard,"available",return_value=True),patch.object(core,"motion_levels",side_effect=[core.MediaError("failure"),[0]*5]):
            logs=[];trace={}
            self.assertEqual(core.analyze(m,None,None,guard_motion=True,log=logs.append,trace=trace.update),[])
            self.assertTrue(any("недоступна" in l for l in logs));self.assertNotIn("motion_guard",trace)
