"""K/D/A fallback decoding and conservative counter confirmation."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,playerkills as p,studio_worker,storage
from pulseclip.cache import fingerprint

class CounterTests(unittest.TestCase):
    def feed(self,values,step=1.):
        tracker=p.KdaTracker(step=step)
        for i,value in enumerate(values):tracker.observe(i*step,value)
        return tracker
    def test_one_missing_frame_and_changing_assists(self):
        t=self.feed([(0,0,0)]*2+[(1,0,0),None,(1,0,1),(1,0,1)])
        self.assertEqual([(e.time,e.count) for e in t.events],[(2.,1)])
        self.assertEqual(t.baseline,(1,0,1))
    def test_missing_frame_does_not_confirm_large_jump(self):
        t=self.feed([(0,0,0)]*2+[(4,0,0),None,(4,0,0),(4,0,0),(0,0,0)])
        self.assertEqual(t.events,[])
    def test_two_missing_frames_require_new_confirmation(self):
        t=self.feed([(0,0,0)]*2+[(1,0,0),None,None,(1,0,0),(0,0,0)])
        self.assertEqual(t.events,[])
    def test_conflicting_kill_count_cannot_confirm(self):
        t=self.feed([(0,0,0)]*2+[(1,0,0),None,(2,0,0),(0,0,0)])
        self.assertEqual(t.events,[])
    def test_long_gap_is_reported_but_not_localized(self):
        t=self.feed([(2,1,1)]*2+[None]*20+[(4,1,1)]*2+[(5,1,1)]*2)
        self.assertEqual([(e.time,e.count) for e in t.events],[(24.,1)])
        self.assertEqual(t.unlocalized,[{"start":1.,"end":22.,"count":2}])
    def test_half_second_gap_uses_recording_time(self):
        t=self.feed([(0,0,0)]*2+[(1,0,0),None,(1,0,1)],.5)
        self.assertEqual([(e.time,e.uncertainty) for e in t.events],[(1.,.5)])
    def test_auxiliary_ocr_glitch_does_not_poison_kills(self):
        t=self.feed([(0,0,0)]*2+[(1,0,90)]*6+[(2,0,0),None,(2,0,1),(3,0,1),(3,0,1)])
        self.assertEqual([(e.time,e.count) for e in t.events],[(2.,1),(8.,1),(11.,1)])
        self.assertEqual(t.resets,0)
        self.assertEqual(t.baseline,(3,0,1))
        self.assertEqual(t.aux_glitches,6)
    def test_65_minute_counter_stress(self):
        import random
        rng=random.Random(2027);expected=list(range(100,3700,115))
        k=d=a=0;tracker=p.KdaTracker()
        for t in range(3900):
            if t in expected:k+=1
            if t%257==100:d+=1
            if t%103==90:a+=1
            raw=(k,d,a)
            if rng.random()<.14:raw=None
            elif rng.random()<.02:raw=(k,d,99)
            tracker.observe(float(t),raw)
        self.assertEqual(sum(e.count for e in tracker.events),len(expected))
        self.assertEqual(tracker.resets,0)
        self.assertGreater(tracker.aux_glitches,0)
        self.assertTrue(all(min(abs(e.time-q) for q in expected)<=3 for e in tracker.events))
    def test_auxiliary_guard_does_not_mask_counter_reset(self):
        t=self.feed([(5,4,7)]*2+[(0,0,0)]*6+[(1,0,0)]*2)
        self.assertEqual(t.resets,1)
        self.assertEqual([(e.time,e.count) for e in t.events],[(8.,1)])
    def test_reset_requires_consecutive_reads(self):
        t=self.feed([(5,2,1)]*2+[(0,0,0)]*3+[None]+[(0,0,0)]*3)
        self.assertEqual(t.resets,0)
        self.assertEqual(t.baseline,(5,2,1))

class ReviewTests(unittest.TestCase):
    def test_review_clip_is_manual_and_not_confirmed(self):
        c=p.review_clip({"start":20,"end":45,"count":2},120)
        self.assertEqual((c.start,c.end),(15,50))
        self.assertTrue(c.manual)
        self.assertEqual(c.score_details["possible_kills"],2)
        self.assertNotIn("player_kills",c.score_details)
    def test_invalid_or_overlong_review(self):
        self.assertEqual(p.review_intervals([None,{"start":-1,"end":3,"count":2},{"start":4,"end":6,"count":True},{"start":1,"end":float("inf"),"count":2}],100),[])
        with self.assertRaises(ValueError):p.review_clip({"start":5,"end":95,"count":1},120)
    def test_recording_bounds(self):
        c=p.review_clip({"start":1,"end":18,"count":1},20)
        self.assertEqual((c.start,c.end),(0,20))

class CropTests(unittest.TestCase):
    def test_discovery_ocr_cache_includes_unreadable_results(self):
        from collections import OrderedDict
        m=core.Media("synthetic",10,1920,1080,[])
        roi=p.DOTA_LEFT_ROI;w,h=160,40
        crop=(b"P5\n160 40\n255\n"+bytes([20])*(w*h),w,h)
        cache=OrderedDict()
        with patch.object(core,"binary",return_value="tesseract"),patch.object(p,"_ocr_pgm",return_value=None) as ocr:
            for i in range(10):self.assertIsNone(p.read_roi_at(m,roi,i,prepared=crop,ocr_cache=cache))
            self.assertEqual(ocr.call_count,2)
    def test_real_1440p_crops_equal_single_decode(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"pattern.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","testsrc2=size=2560x1440:rate=5:duration=1",
                                 "-c:v","libx264","-preset","ultrafast","-threads","2",src),None)
            m=core.probe(src);rois=list(p._left_presets())[2:]
            batches=p._crop_many(m,rois,.4)
            self.assertEqual(set(batches),set(rois))
            for roi in rois:
                image,w,h=p._crop_frame(m,roi,.4)
                cropped,bw,bh=batches[roi]
                self.assertEqual((w,h),(bw,bh))
                self.assertEqual(image[-w*h:],cropped[-w*h:],roi)
    def test_reuses_prepared_crops_across_presets(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"fake.mkv";src.write_bytes(b"synthetic")
            m=core.Media(str(src),600,1920,1080,[])
            rois=list(p._left_presets());target=rois[-1]
            def batch(m,rois,t,stop):
                return {roi:(str(t).encode(),1,1) for roi in rois}
            def read(m,roi,t,stop=None,**kw):
                if roi in rois[2:]:self.assertIsNotNone(kw.get("prepared"))
                return (int(t//60),0,1) if roi==target and t>=100 else None
            with patch.object(p,"_crop_many",side_effect=batch) as crops,patch.object(p,"read_roi_at",side_effect=read):
                self.assertEqual(p._verified_left(m,at=10),target)
                times=[c.args[2] for c in crops.call_args_list]
                self.assertEqual(len(times),len(set(times)))
                self.assertLessEqual(len(times),len(p._sample_times(m,10)))
    def test_batch_failure_falls_back_to_original(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"fake.mkv";src.touch();m=core.Media(str(src),600,1920,1080,[])
            target=list(p._left_presets())[3]
            def read(m,roi,t,stop=None,**kw):
                return (int(t//60),0,1) if roi==target else None
            with patch.object(p,"_crop_many",side_effect=core.MediaError("unavailable")) as crops,patch.object(p,"read_roi_at",side_effect=read):
                self.assertEqual(p._verified_left(m),target)
                self.assertEqual(crops.call_count,1)
    def test_cancel_does_not_trigger_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"fake.mkv";src.touch();m=core.Media(str(src),600,1920,1080,[])
            with patch.object(p,"_crop_many",side_effect=core.Cancelled()),patch.object(p,"read_roi_at",return_value=None):
                with self.assertRaises(core.Cancelled):p._verified_left(m)
    def test_lobby_playhead_does_not_reject_otherwise_readable_roi(self):
        m=core.Media("synthetic.mkv",600,1920,1080,[])
        target=list(p._left_presets())[2]
        def read(m,roi,t,stop=None,**kw):
            return (int(t//60),0,1) if roi==target and t>=60 else None
        with patch.object(p,"read_roi_at",side_effect=read):
            self.assertEqual(p._verified_left(m,at=10),target)

class WorkerTests(unittest.TestCase):
    def test_uncertain_counter_increments_are_reported(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            src=Path(d)/"fake.mkv";src.write_bytes(b"synthetic")
            m=core.Media(str(src),100,1920,1080,[])
            stats={"frames":100,"readable":80,"resets":0,"unlocalized_kills":2,"unlocalized":[{"start":5,"end":25,"count":2}]}
            job={"kind":"analyze","mode":"ocr","media":m.__dict__,"identity":fingerprint(src),"roi":list(p.DOTA_LEFT_ROI),"cache":False}
            with patch.object(p,"preflight",return_value={"ok":True,"note":"ok","gpu":False}),patch.object(p,"scan",return_value=([],stats)):
                r=studio_worker.execute(job,threading.Event(),lambda *a:None,lambda s:None)
            self.assertEqual(r["clips"],[])
            self.assertIn("2 возможных убийств",r["note"])
if __name__=="__main__":unittest.main()
