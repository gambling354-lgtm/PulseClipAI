import tempfile,unittest,json,shutil
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,storage,reporting
class BatchTests(unittest.TestCase):
    def test_existing_queue_schema_migration(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"old.mkv";p.write_bytes(b"abc");s=p.stat()
            with storage.db() as con:
                con.execute("CREATE TABLE queue_jobs(path TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,state TEXT,attempts INTEGER,error TEXT,updated REAL)")
                con.execute("INSERT INTO queue_jobs VALUES(?,?,?,'pending',0,'',0)",(str(p),s.st_size,s.st_mtime_ns))
            self.assertEqual(len(storage.queue_rows()),1);self.assertEqual(storage.manual_pending(),set())
            self.assertTrue(storage.enqueue(str(p),manual=True));self.assertIn(str(p),storage.manual_pending())
    def test_explicit_batch_requeue_and_cancel(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"x.mkv";p.write_bytes(b"123");path=str(p)
            self.assertTrue(storage.enqueue(path,manual=True));self.assertFalse(storage.enqueue(path,manual=True))
            self.assertTrue(storage.cancel_pending(path));self.assertNotIn(path,storage.manual_pending())
            self.assertTrue(storage.enqueue(path,manual=True));self.assertTrue(storage.claim(path))
            storage.finish_job(path,"done");self.assertTrue(storage.enqueue(path,manual=True))
    def test_observe_selected_file(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.mkv";p.write_bytes(b"1");w=storage.Watcher(10)
            self.assertFalse(w.observe(str(p),0));self.assertFalse(w.observe(str(p),9));self.assertTrue(w.observe(str(p),10))
            p.write_bytes(b"12");self.assertFalse(w.observe(str(p),11))
    def test_source_change_without_cache(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.mkv";p.write_bytes(b"x");m=core.Media(str(p),5,320,180,[])
            def change(*args):p.write_bytes(b"new");return [0]*5
            with patch.object(core,"motion_levels",change):
                with self.assertRaises(core.MediaError):core.analyze(m,None,None)
    def test_score_filter_preserves_manual(self):
        m=core.Media("unused",20,320,180,[])
        with patch.object(core,"motion_levels",return_value=[0]*20):
            c=core.analyze(m,None,None,min_score=99,markers=[{"time":8,"label":"x"}])
        self.assertEqual(len(c),1);self.assertEqual(c[0].category,"Ручная метка")
    def test_report_sanitized(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"actual.mp4";p.write_bytes(b"data");dest=Path(d)/"report.json"
            clip=core.Clip(0,1,80,[],transcript="private")
            reporting.write_report(dest,"/secret/path/source.mkv",[clip],[p])
            x=json.loads(dest.read_text());self.assertEqual(x["source"],"source.mkv");self.assertEqual(x["outputs"][0]["bytes"],4);self.assertNotIn("private",dest.read_text());self.assertNotIn("/secret",dest.read_text())
class BatchIntegration(unittest.TestCase):
    def test_two_selected_jobs(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            root=Path(d);a=root/"a.mkv";b=root/"b.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=3","-f","lavfi","-i","sine=frequency=440:duration=3","-map","0:v","-map","1:a","-c:v","libx264","-c:a","aac",str(a)))
            shutil.copyfile(a,b)
            for p in (a,b):storage.enqueue(str(p),manual=True)
            out=root/"output";out.mkdir()
            for path in sorted(storage.manual_pending()):
                self.assertTrue(storage.claim(path));m=core.probe(path)
                clips=core.analyze(m,0,None,count=1,length=1,markers=[{"time":1,"label":"test"}])
                p=out/(Path(path).stem+".mp4");c=clips[0]
                core.export(m,c.start,c.end,p,nvenc=False,fps=30,quality="fast")
                reporting.write_report(out/(Path(path).stem+".json"),path,clips,[p])
                storage.finish_job(path,"done")
            self.assertEqual(len(list(out.glob("*.mp4"))),2)
            self.assertEqual([x[3] for x in storage.queue_rows()],["done","done"])
if __name__=="__main__":unittest.main()
