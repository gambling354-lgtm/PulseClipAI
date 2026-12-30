import os, shutil, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,storage,compilation,catalog
from pulseclip.cache import fingerprint

def item(p,a,b,score,**kw):
    return compilation.Item(str(p),(),core.Clip(a,b,score,[],**kw))

class PlanTests(unittest.TestCase):
    def test_cross_source_overlap_budget_and_order(self):
        items=[item("a",0,10,75),item("a",5,15,85),item("b",0,10,95)]
        plan=compilation.plan(items,20,"hook")
        self.assertEqual(plan["selected"],[2,1])
        self.assertEqual(plan["duration"],20)
        self.assertEqual(compilation.validate([items[2],items[1]],20),20)
        with self.assertRaises(ValueError):compilation.validate(items,0)
        with self.assertRaises(ValueError):compilation.validate([items[2],items[1]],19)
    def test_collection_filters_and_stale(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"a.mkv";p.write_bytes(b"old")
            storage.remember(str(p),[core.Clip(0,1,80,[],rating=1),core.Clip(2,3,90,[],rating=-1),core.Clip(4,5,50,[])])
            items,skipped=compilation.collect([p,p],only_approved=True)
            self.assertEqual(len(items),1);self.assertEqual(skipped,[])
            p.write_bytes(b"new recording")
            self.assertEqual(compilation.collect([p]),([],[str(p)]))
            with self.assertRaises(core.MediaError):compilation.verify(items[0])

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealCompilation(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.root=Path(td.name)
        p=patch.object(storage,"ROOT",self.root/"state");p.start();self.addCleanup(p.stop)
        self.red=self.root/"красный.mkv";self.blue=self.root/"синий.mkv"
        core.run(core.ffmpeg("-f","lavfi","-i","color=red:size=320x180:rate=30:duration=2","-f","lavfi","-i","sine=frequency=440:sample_rate=44100:duration=2","-c:v","libx264","-c:a","aac",self.red))
        core.run(core.ffmpeg("-f","lavfi","-i","color=blue:size=320x180:rate=60:duration=2","-c:v","libx264",self.blue))
        storage.remember(str(self.red),[core.Clip(0,1.2,45,[],segments=[{"start":.1,"end":.5,"text":"red test"}])])
        storage.remember(str(self.blue),[core.Clip(0,1.2,95,[],segments=[{"start":.1,"end":.5,"text":"blue test"}])])
        self.items,_=compilation.collect([self.red,self.blue])
    def test_actual_compilation_order_audio_srt_catalog(self):
        from pulseclip import quality
        chosen=[self.items[i] for i in compilation.plan(self.items,3,"hook")["selected"]]
        d=self.root/"result.mp4"
        result=compilation.render(chosen,d,nvenc=False,budget=3,resolution="720",fps=30,quality="fast",srt=True,verify_decode=True)
        self.assertEqual(result["encoder"],"libx264")
        m=core.probe(d)
        self.assertEqual((m.width,m.height,m.fps,len(m.audio)),(720,1280,30,1))
        self.assertAlmostEqual(m.duration,2.4,delta=.2)
        def rgb(t):
            return core.run(core.ffmpeg("-ss",str(t),"-i",d,"-frames:v","1","-vf","crop=10:10,scale=1:1,format=rgb24","-f","rawvideo","pipe:1"))
        a,b=rgb(.5),rgb(1.7)
        self.assertGreater(a[2],a[0]+80);self.assertGreater(b[0],b[2]+80)
        # Audio track is present across both pieces, first genuinely silent.
        levels=core.audio_levels(m,0);self.assertLess(levels[0],-60);self.assertGreater(levels[1],-45)
        text=d.with_suffix(".srt").read_text(encoding="utf-8-sig")
        self.assertLess(text.index("blue test"),text.index("red test"))
        compilation.write_manifest(result,d.with_suffix(".json"))
        self.assertNotIn(str(self.root),d.with_suffix(".json").read_text())
        self.assertTrue(catalog.register(d,[self.blue,self.red],"compilation",result["encoder"]))
        row=catalog.rows("красный")[0];self.assertEqual(row["kind"],"compilation");self.assertEqual(len(row["sources"]),2)
    def test_stale_cancel_and_existing(self):
        d=self.root/"result.mp4";event=threading.Event();event.set()
        with self.assertRaises(core.Cancelled):compilation.render(self.items,d,stop=event)
        self.assertFalse(d.exists())
        d.write_bytes(b"keep")
        with self.assertRaises(ValueError):compilation.render(self.items,d)
        self.assertEqual(d.read_bytes(),b"keep");d.unlink()
        self.blue.write_bytes(b"changed")
        with self.assertRaises(core.MediaError):compilation.render(self.items,d)
        self.assertFalse(d.exists());self.assertEqual(list(self.root.glob(".*.tmp.mp4")),[])
    def test_nvenc_fallback_rebuilds_previous(self):
        original=core.export;calls=[]
        def fake(*args,**kwargs):
            hardware=args[6];calls.append(hardware)
            # Actual CPU encoding, model encoder success on first part only.
            result=original(*args[:6],False,*args[7:],**kwargs)
            return "h264_nvenc" if len(calls)==1 else result
        with patch.object(core,"export",side_effect=fake):
            r=compilation.render(self.items,self.root/"fall.mp4",nvenc=True,resolution="720",fps=30,quality="fast")
        self.assertEqual(calls,[True,True,False]);self.assertEqual(r["encoder"],"libx264")

class CatalogMigration(unittest.TestCase):
    def test_old_schema_is_preserved(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"legacy.mp4";p.write_bytes(b"old");st=p.stat()
            with storage.db() as con:
                con.execute("""CREATE TABLE export_catalog(path TEXT PRIMARY KEY, source TEXT NOT NULL,kind TEXT NOT NULL,created REAL NOT NULL,size INTEGER NOT NULL,mtime INTEGER NOT NULL,encoder TEXT NOT NULL,duration REAL NOT NULL,width INTEGER NOT NULL,height INTEGER NOT NULL,fps REAL NOT NULL,start REAL,end REAL,score INTEGER)""")
                con.execute("INSERT INTO export_catalog VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(str(p),"old.mkv","clip",1,st.st_size,st.st_mtime_ns,"libx264",1,720,1280,30,0,1,80))
            row=catalog.rows()[0];self.assertEqual(row["path"],str(p));self.assertEqual(row["sources"],["old.mkv"]);self.assertEqual(row["score"],80)
    def test_multi_source_optimizer_against_brute_force(self):
        import itertools,random
        r=random.Random(18)
        for _ in range(25):
            items=[item(r.choice(("a","b","c")),a:=r.randrange(0,12),a+r.randrange(1,6),r.randrange(1,100)) for i in range(8)]
            budget=r.randrange(2,15);chosen=compilation.plan(items,budget)["selected"]
            expected=0
            for n in range(1,len(items)+1):
                for indices in itertools.combinations(range(len(items)),n):
                    try:compilation.validate([items[i] for i in indices],budget)
                    except ValueError:continue
                    expected=max(expected,sum(items[i].clip.score for i in indices))
            self.assertEqual(sum(items[i].clip.score for i in chosen),expected)
