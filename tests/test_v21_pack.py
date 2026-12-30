import os,sys,subprocess,unittest, tempfile, shutil,json,threading
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,compilation,reelpack,storage,catalog,quality
from pulseclip.cache import fingerprint

def item(source,a,b,score=70):
    return compilation.Item(source,(),core.Clip(a,b,score,[]))

class Plan(unittest.TestCase):
    def test_multiple_bins_no_overlap_and_long_exclusion(self):
        items=[item("a",0,18,98),item("a",1,10,50),item("a",30,41,90),item("b",0,18,83),item("b",30,41,80),item("b",50,120,99)]
        result=reelpack.plan(items,30,3)
        flat=[i for group in result["groups"] for i in group]
        self.assertEqual(set(flat),{0,2,3,4})
        self.assertEqual(len(flat),len(set(flat)))
        self.assertTrue(all(x<=30 for x in result["durations"]))
        self.assertEqual(len(result["groups"]),2)
        self.assertIn("Длиннее",result["decisions"][-1]["reason"])
    def test_max_reels_and_reserve(self):
        items=[item("a",0,10,100),item("b",0,10,60),item("c",0,20,90)]
        r=reelpack.plan(items,20,1)
        self.assertEqual(r["groups"],[[0]])
        self.assertIn("Лимит",r["decisions"][1]["reason"])
        self.assertIn("Длиннее",r["decisions"][2]["reason"])
        with self.assertRaises(ValueError):reelpack.plan(items,0)
    def test_stale_history_write_is_refused(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"source.mkv";p.write_bytes(b"a")
            old=core.Clip(0,1,80,[]);storage.remember(str(p),[old]);s=p.stat();p.write_bytes(b"changed")
            with self.assertRaises(ValueError):storage.remember(str(p),[core.Clip(0,2,99,[])],(s.st_size,s.st_mtime_ns))
            self.assertIsNone(storage.stored(str(p)))
            self.assertIn('"score": 80',storage.history()[0][3])
    def test_cancellation_keeps_completed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"file.mkv";src.write_bytes(b"synthetic")
            sig=tuple(fingerprint(src));items=[compilation.Item(str(src),sig,core.Clip(i,i+1,80,[])) for i in (0,2)]
            recipe=reelpack.plan(items,1.5,2);stop=threading.Event()
            def fake(chosen,dest,*args,**kw):
                Path(dest).write_bytes(b"mock-completed");stop.set()
                return {"path":str(dest),"duration":1.02,"encoder":"libx264"}
            out=root/"pack"
            with patch.object(compilation,"render",side_effect=fake),patch.object(catalog,"register"):
                with self.assertRaises(core.Cancelled):reelpack.render(items,recipe,out,stop=stop)
            report=json.loads((out/"reel_pack.json").read_text())
            self.assertEqual(report["status"],"cancelled")
            self.assertEqual([r["status"] for r in report["reels"]],["done","pending"])
            self.assertTrue((out/"reel_01.mp4").exists());self.assertFalse((out/"reel_02.mp4").exists())
            with self.assertRaises(FileExistsError):reelpack.render(items,recipe,out)
@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealPack(unittest.TestCase):
    def test_two_independent_reels_cli(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            root=Path(d);recs=[]
            for n,color in enumerate(("red","blue")):
                p=root/f"{color}.mkv";core.run(core.ffmpeg("-f","lavfi","-i",f"color={color}:size=320x180:rate=30:duration=2","-f","lavfi","-i",f"sine=frequency={440+440*n}:duration=2","-c:v","libx264","-preset","ultrafast","-c:a","aac",p))
                storage.remember(str(p),[core.Clip(0,1.2,90-n*10,[],rating=1)]);recs.append(p)
            items,_=compilation.collect(recs);plan=reelpack.plan(items,2,3)
            out=root/"pack";r=reelpack.render(items,plan,out,nvenc=False,resolution="720",fps=30,quality="fast",verify_decode=True)
            self.assertEqual(r["manifest"]["status"],"done")
            self.assertEqual(len(r["manifest"]["reels"]),2)
            self.assertEqual(len(catalog.rows()),2)
            for row in r["manifest"]["reels"]:
                m=core.probe(out/row["file"])
                self.assertEqual((m.width,m.height,m.fps),(720,1280,30))
                self.assertLess(m.duration,2);self.assertEqual(m.audio[0]["codec"],"aac")
            self.assertNotIn(str(root),(out/"reel_pack.json").read_text())
