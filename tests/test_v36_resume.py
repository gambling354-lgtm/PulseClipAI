"""Resumable OCR prefix: actual cache files, exact raw frame hashes."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,playerkills as p,storage,studio_worker
from pulseclip.cache import FeatureCache,fingerprint

class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/"record.mkv";self.source.write_bytes(b"synthetic identity")
        self.media=core.Media(str(self.source),40,1920,1080,[])
        self.roi=(.8,.05,.06,.02);self.cache=FeatureCache(self.root/"cache",self.source)
        _,_,w,h=p._pixels(self.media,self.roi);self.size=min(640,max(160,w*3))*min(180,max(40,h*3))
        self.frames=[bytes([20+i])*self.size for i in range(40)]
    def tearDown(self):self.temp.cleanup()
    def scan(self,frames=None,*,cancel_at=None,cache=True,gpu=False,fail=None):
        calls=[]
        data=self.frames if frames is None else frames
        def blocks(*args,**kwargs):
            for i,frame in enumerate(data):
                if i==cancel_at:raise core.Cancelled()
                yield frame
            if fail:raise fail
        def ocr(image):
            calls.append(image[-1]);v=image[-1]
            return ((v-20)//6,0,0) if 20<=v<80 else None
        with patch.object(core,"pipe_blocks",side_effect=blocks),patch.object(core,"ffmpeg",return_value=["ffmpeg"]):
            result=p.scan(self.media,self.roi,step=1.,ocr=ocr,gpu=gpu,checkpoint=self.cache if cache else None)
        return result,calls
    def saved(self,gpu=False,step=1.,roi=None):
        return self.cache.get(p.checkpoint_key(roi or self.roi,step,gpu))
    def test_resume_matches_uninterrupted_including_pending_confirmation(self):
        expected,full_calls=self.scan(cache=False)
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=19)
        self.assertEqual(len(self.saved()["rows"]),19)
        actual,calls=self.scan()
        self.assertEqual(actual[0],expected[0])
        self.assertEqual(actual[1]["resumed_frames"],19)
        self.assertLess(len(calls),len(full_calls))
        self.assertTrue(any(e.time==18. for e in actual[0]))
    def test_cancel_during_verification_preserves_longer_checkpoint(self):
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=25)
        before=self.saved()
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=5)
        self.assertEqual(self.saved(),before)
    def test_first_mismatch_invalidates_suffix_not_prefix(self):
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=20)
        changed=list(self.frames);changed[7]=bytes([45])*self.size
        expected,_=self.scan(changed,cache=False)
        actual,_=self.scan(changed)
        self.assertEqual(actual[0],expected[0])
        self.assertEqual(actual[1]["resumed_frames"],7)
        self.assertEqual(len(self.saved()["rows"]),40)
    def test_cpu_decode_error_saves_completed_prefix(self):
        with self.assertRaises(core.MediaError):self.scan(self.frames[:16],fail=core.MediaError("decoder failed"))
        self.assertEqual(len(self.saved()["rows"]),16)
        actual,_=self.scan()
        self.assertEqual(actual[1]["resumed_frames"],16)
    def test_oserror_saves_prefix(self):
        with self.assertRaises(OSError):self.scan(self.frames[:7],fail=OSError("read error"))
        self.assertEqual(len(self.saved()["rows"]),7)
    def test_truncated_frame_not_marked_complete(self):
        with self.assertRaises(core.MediaError):self.scan(self.frames[:8]+[b"bad"])
        self.assertEqual(len(self.saved()["rows"]),8)
    def test_empty_stream_not_complete(self):
        with self.assertRaises(core.MediaError):self.scan([])
        self.assertIsNone(self.saved())
    def test_backend_roi_and_step_have_separate_caches(self):
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=15)
        self.assertIsNone(self.saved(gpu=True));self.assertIsNone(self.saved(step=.5))
        self.assertIsNone(self.saved(roi=(.75,.05,.06,.02)))
    def test_source_change_invalidates_resume(self):
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=15)
        self.source.write_bytes(b"changed identity")
        self.assertIsNone(self.saved())
        self.cache=FeatureCache(self.root/"cache",self.source)
        actual,_=self.scan()
        self.assertEqual(actual[1]["resumed_frames"],0)
    def test_malformed_cache_ignored(self):
        self.cache.put(p.checkpoint_key(self.roi,1.,False),{"rows":[["bad",[1,0,0]]]})
        actual,_=self.scan()
        self.assertEqual(actual[1]["resumed_frames"],0)
    def test_shorter_decode_does_not_destroy_checkpoint(self):
        with self.assertRaises(core.Cancelled):self.scan(cancel_at=20)
        before=self.saved()
        with self.assertRaises(core.MediaError):self.scan(self.frames[:10])
        self.assertEqual(self.saved(),before)
    def test_complete_replay_requires_no_ocr(self):
        expected,_=self.scan()
        actual,calls=self.scan()
        self.assertEqual(expected[0],actual[0]);self.assertEqual(calls,[])
        self.assertEqual(actual[1]["resumed_frames"],40)
    def test_abrupt_interruption_has_periodic_checkpoint(self):
        def blocks(*a,**kw):
            yield from self.frames[:35]
            raise RuntimeError("simulated process crash")
        with patch.object(core,"pipe_blocks",side_effect=blocks),patch.object(core,"ffmpeg",return_value=["ffmpeg"]):
            with self.assertRaises(RuntimeError):
                p.scan(self.media,self.roi,ocr=lambda img:(0,0,0),checkpoint=self.cache)
        saved=len(self.saved()["rows"]);self.assertGreaterEqual(saved,30)
        actual,_=self.scan();self.assertEqual(actual[1]["resumed_frames"],saved)
    def test_gpu_fallback_does_not_reuse_different_backend(self):
        def broken(*a,**kw):
            yield from self.frames[:8]
            raise core.MediaError("gpu decode error")
        def cpu(*a,**kw):yield from self.frames
        with patch.object(core,"pipe_blocks",side_effect=[broken(),cpu()]),patch.object(core,"ffmpeg",return_value=["ffmpeg"]):
            events,stats=p.scan(self.media,self.roi,gpu=True,ocr=lambda img:(0,0,0),checkpoint=self.cache)
        self.assertEqual(stats["decoder"],"CPU");self.assertEqual(stats["resumed_frames"],0)
        self.assertEqual(len(self.saved(gpu=True)["rows"]),8)
    def test_cache_delete_is_scoped(self):
        a,b=["a"],["b"];self.cache.put(a,1);self.cache.put(b,2)
        self.assertTrue(self.cache.delete(a));self.assertIsNone(self.cache.get(a));self.assertEqual(self.cache.get(b),2)

class RealMediaTests(unittest.TestCase):
    def test_variable_frame_rate_real_decoder_resume(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"variable.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","testsrc2=size=320x180:rate=20:duration=8",
                "-vf",r"select=not(mod(n\,3))+not(mod(n\,7))","-fps_mode","vfr","-c:v","libx264","-threads","2",src),None)
            m=core.probe(src);roi=(.6,.1,.2,.1);cache=FeatureCache(root/"cache",src);stop=threading.Event()
            def ocr(image):return (0,0,0)
            expected,full=p.scan(m,roi,step=.5,ocr=ocr)
            def progress(frac,message):
                if frac>=.25:stop.set()
            with self.assertRaises(core.Cancelled):p.scan(m,roi,stop,progress,step=.5,ocr=ocr,checkpoint=cache)
            saved=cache.get(p.checkpoint_key(roi,.5,False))
            self.assertTrue(saved["rows"])
            result,stats=p.scan(m,roi,step=.5,ocr=ocr,checkpoint=cache)
            self.assertEqual(result,expected)
            self.assertEqual(stats["frames"],full["frames"])
            self.assertEqual(stats["resumed_frames"],len(saved["rows"]))

class WorkerTests(unittest.TestCase):
    def test_explicit_recompute_does_not_use_old_result_or_checkpoint(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            src=Path(d)/"fake.mkv";src.write_bytes(b"identity")
            m=core.Media(str(src),100,1920,1080,[]);roi=list(p.DOTA_LEFT_ROI)
            fc=FeatureCache(storage.ROOT/"cache",src);key=["player-kda-v10",roi,1.]
            fc.put(key,{"events":[],"stats":{"frames":100,"readable":100,"resets":0}})
            fc.put(p.checkpoint_key(roi,1.,False),{"rows":[["0"*32,[0,0,0]]]})
            job={"kind":"analyze","mode":"ocr","media":m.__dict__,"identity":fingerprint(src),"roi":roi,"fresh_kda":True,"prefs":{"personalize":False}}
            def scan(*args,**kw):
                self.assertIsNone(fc.get(key));self.assertIsNone(fc.get(p.checkpoint_key(roi,1.,False)))
                return [p.Kill(30)],{"frames":100,"readable":100,"resets":0}
            with patch.object(p,"preflight",return_value={"ok":True,"note":"ok","gpu":False}),patch.object(p,"scan",side_effect=scan) as called:
                result=studio_worker.execute(job,threading.Event(),lambda *a:None,lambda s:None)
            called.assert_called_once();self.assertEqual(result["clips"][0]["score_details"]["player_kills"],1)

    def test_cancel_keeps_roi_and_completed_scan_clears_checkpoint(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            src=Path(d)/"fake.mkv";src.write_bytes(b"same identity")
            m=core.Media(str(src),100,1920,1080,[]);roi=list(p.DOTA_LEFT_ROI)
            job={"kind":"analyze","mode":"ocr","media":m.__dict__,"identity":fingerprint(src),"roi":None,"prefs":{"personalize":False}}
            def call():return studio_worker.execute(job,threading.Event(),lambda *a:None,lambda s:None)
            def interrupted(*args,**kw):
                kw["checkpoint"].put(p.checkpoint_key(roi,1.,False),{"rows":[["0"*32,[0,0,0]]]})
                raise core.Cancelled
            good={"frames":100,"readable":95,"resets":0,"resumed_frames":1}
            fc=FeatureCache(storage.ROOT/"cache",src)
            with patch.object(p,"discover",return_value=roi) as discover,patch.object(p,"preflight",return_value={"ok":True,"note":"ok","gpu":False}),patch.object(p,"scan",side_effect=interrupted):
                with self.assertRaises(core.Cancelled):call()
                discover.assert_called_once()
            self.assertEqual(fc.get(studio_worker.KDA_ROI_KEY),roi)
            self.assertIsNotNone(fc.get(p.checkpoint_key(roi,1.,False)))
            with patch.object(p,"discover",side_effect=AssertionError("should reuse auto ROI")),patch.object(p,"preflight",return_value={"ok":True,"note":"ok","gpu":False}),patch.object(p,"scan",return_value=([p.Kill(30)],good)) as scan:
                r=call();self.assertEqual(r["clips"][0]["score_details"]["player_kills"],1)
                self.assertIsNotNone(scan.call_args.kwargs["checkpoint"])
            self.assertIsNone(fc.get(p.checkpoint_key(roi,1.,False)))
            with patch.object(p,"scan",side_effect=AssertionError("should reuse completed result")):
                self.assertEqual(call()["clips"][0]["score_details"]["player_kills"],1)

if __name__=="__main__":unittest.main()
