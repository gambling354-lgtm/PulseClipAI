import json, tempfile, unittest, threading, math
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, editing, ranking, storage, focus, markers, demo
from pulseclip.cache import FeatureCache
class CacheQueueTests(unittest.TestCase):
    def test_cache_identity_and_atomic_read(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"source.mkv";p.write_bytes(b"first")
            c=FeatureCache(root/"cache",p);self.assertIsNone(c.get(["motion"]));self.assertTrue(c.put(["motion"],[1,2]))
            self.assertEqual(c.get(["motion"]),[1,2]);p.write_bytes(b"other")
            self.assertIsNone(c.get(["motion"]));self.assertFalse(c.put(["motion"],[3]))
            self.assertIsNone(FeatureCache(root/"cache",p).get(["motion"]))
    def test_cache_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"source";p.write_bytes(b"x")
            c=FeatureCache(root/"cache",p,100)
            for i in range(10):c.put(["key",i],["x"*25])
            self.assertLessEqual(sum(x.stat().st_size for x in (root/"cache").glob("*.json")),100)
            FeatureCache.clear(root/"cache");self.assertFalse(list((root/"cache").glob("*.json")))
    def test_reuse_features(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.mkv";p.write_bytes(b"abc");m=core.Media(str(p),20,100,100,[{"title":"game"}])
            c=FeatureCache(Path(d)/"cache",p)
            with patch.object(core,"audio_levels",return_value=[0]*10+[20]*3+[0]*7) as au,patch.object(core,"motion_levels",return_value=[0]*20) as mo:
                first=core.analyze(m,0,None,cache=c,count=2,length=6)
                later=core.analyze(m,0,None,cache=c,count=2,length=6)
                self.assertEqual(first,later);self.assertEqual(au.call_count,1);self.assertEqual(mo.call_count,1)
    def test_queue_recovery_retry_and_claim(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"a.mkv";p.write_bytes(b"data");path=str(p.resolve())
            self.assertTrue(storage.enqueue(path));self.assertFalse(storage.enqueue(path))
            self.assertTrue(storage.claim(path));self.assertFalse(storage.claim(path))
            storage.recover_jobs();self.assertEqual(storage.queue_rows()[0][3],"pending")
            self.assertTrue(storage.claim(path));storage.finish_job(path,"failed","bad media")
            self.assertEqual(storage.queue_rows()[0][3],"failed");self.assertTrue(storage.retry_job(path))
            self.assertTrue(storage.claim(path));storage.finish_job(path,"done")
            self.assertEqual(storage.queue_rows()[0][4],3)
            p.write_bytes(b"new");self.assertTrue(storage.enqueue(path));self.assertEqual(storage.queue_rows()[0][3],"pending")
    def test_queue_changed_file(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"a.mkv";p.write_bytes(b"1");storage.enqueue(str(p));p.write_bytes(b"22")
            self.assertFalse(storage.claim(str(p)))
    def test_single_instance(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            with storage.instance_lock() as a:
                self.assertTrue(a)
                with storage.instance_lock() as b:self.assertFalse(b)
            with storage.instance_lock() as c:self.assertTrue(c)
    def test_preferences(self):
        f=ranking.learned_weights([(1,[0,1,0])]*10+[(-1,[1,0,0])]*10)
        self.assertGreater(f[1],1);self.assertLess(f[0],1);self.assertEqual(ranking.learned_weights([(1,[1,0,0])]),(1,1,1))
    def test_preserve_ratings(self):
        old=core.Clip(0,10,20,[],favorite=True,rating=1);new=core.Clip(1,11,40,[])
        storage.preserve_edits([new],[old]);self.assertTrue(new.favorite);self.assertEqual(new.rating,1);self.assertEqual(new.score,40)
    def test_markers_seed_quiet(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"markers.csv";p.write_text("time,label\n00:12,Quiet event\n",encoding="utf-8")
            ms=markers.load(p,30);m=core.Media("unused",30,320,180,[])
            with patch.object(core,"motion_levels",return_value=[0]*30):
                cs=core.analyze(m,None,None,count=3,length=8,markers=ms)
            self.assertEqual(cs[0].category,"Ручная метка");self.assertEqual(cs[0].anchor,12)
            self.assertIn("Метка: Quiet event",cs[0].reasons)
    def test_bad_marker(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.csv";p.write_text("time,label\n99,test\n")
            with self.assertRaises(ValueError):markers.load(p,20)
    def test_word_captions_and_srt(self):
        segs=[{"start":2,"end":6,"text":"original","words":[{"start":2+i*.5,"end":2+(i+1)*.5,"word":" word"} for i in range(8)]}]
        cs=editing.captions(segs,2,6)
        self.assertEqual(len(cs),2);self.assertEqual(cs[0]["start"],0);self.assertEqual(cs[-1]["end"],4)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"a.srt";self.assertEqual(editing.write_srt(p,segs,2,6),2);self.assertIn("00:00:00,000 --> 00:00:02,500",p.read_text(encoding="utf-8-sig"))
    def test_focus_path(self):
        a=bytes([0]*2304);b=bytearray(a)
        for y in range(10,25):
            for x in range(45,55):b[y*64+x]=220
        points=focus.path_from_frames([a,bytes(b),a,bytes(b)])
        self.assertGreater(points[-1][1],.6)
        self.assertIn("clip(",focus.expression(points))
class MediaV03(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.d=Path(cls.tmp.name)
        p=cls.d/"scene.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=640x360:r=30:d=4","-f","lavfi","-i","color=c=white:s=80x80:r=30:d=4","-filter_complex","[0:v][1:v]overlay=x='340+45*t':y=100[v]","-map","[v]","-c:v","libx264",str(p)))
        cls.m=core.probe(p)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_follow_export(self):
        p=self.d/"follow.mp4";core.export(self.m,0,2,p,"follow",None,False,fps=30,quality="fast")
        m=core.probe(p);self.assertEqual((m.width,m.height),(1080,1920))
        points=core.focus_points(self.m,0,4)
        self.assertGreater(points[-1][1],.5)
    def test_montage_concat_duration_and_srt(self):
        p=self.d/"montage.mp4"
        c1=core.Clip(0,.8,10,[],segments=[{"start":0,"end":.7,"text":"one"}])
        c2=core.Clip(2,2.9,10,[],segments=[{"start":2,"end":2.8,"text":"two"}])
        core.export_montage(self.m,[c1,c2],p,"crop",None,False,fps=30,quality="fast",srt=True)
        m=core.probe(p);self.assertAlmostEqual(m.duration,1.7,delta=.2)
        text=p.with_suffix(".srt").read_text(encoding="utf-8-sig")
        self.assertIn("one",text);self.assertIn("two",text)
        self.assertFalse(list(self.d.glob(".pulseclip_montage_*")))
if __name__=="__main__":unittest.main()
