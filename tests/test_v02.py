import json, tempfile, unittest, struct
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, editing, ranking, storage, diagnostics, demo
class RankingTests(unittest.TestCase):
    def test_profiles(self):
        g=[0]*30; m=[0]*30; v=[0]*30
        for i in range(5,9): g[i]=1; v[i]=1
        for i in range(19,23): m[i]=1
        action=ranking.candidate_peaks(ranking.evidence(g,m,v,30,"action"),8,4)
        reaction=ranking.candidate_peaks(ranking.evidence(g,m,v,30,"reaction"),8,4)
        self.assertIn(action[0][1],range(5,9)); self.assertIn(reaction[0][1],range(19,23))
    def test_missing_tracks(self):
        rows=ranking.evidence([],[],[0,1,1,1,0],5,"reaction")
        self.assertGreater(rows[2][0],.85)
    def test_adaptive_bounds(self):
        rows=[(.8,i,1,1,1) if 9<=i<=23 else (0,i,0,0,0) for i in range(40)]
        a,b=ranking.choose_bounds(15,10,40,rows,True)
        self.assertLessEqual(a,15); self.assertGreater(b-a,10); self.assertLessEqual(b-a,13.51)
    def test_category(self):
        self.assertEqual(ranking.category(.9,.2,.9,["OCR"],""),"Событие Dota")
        self.assertIn("Реакция",ranking.category(0,0,0,[],"Вот это жесть"))
    def test_subtitle_trim_escape(self):
        s=[dict(start=2,end=5,text="Привет {\\pos(1,1)}"),dict(start=7,end=10,text="Другой"),dict(start=0,end=1,text="нет")]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"cap.ass"; self.assertEqual(editing.write_ass(p,s,4,8),2); data=p.read_text(encoding="utf-8-sig")
            self.assertIn("0:00:00.00,0:00:01.00",data); self.assertIn("0:00:03.00,0:00:04.00",data)
            self.assertNotIn("{\\pos",data); self.assertNotIn("нет",data)
    def test_old_history(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"video.mkv"; p.write_bytes(b"abc"); st=p.stat()
            with storage.db() as con: con.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",(str(p),st.st_size,st.st_mtime_ns,json.dumps([{"start":0,"end":2,"score":70,"reasons":["old"],"transcript":""}]),0))
            c=storage.stored(str(p))[0]; self.assertFalse(c.favorite); self.assertEqual(c.segments,[])
            c.favorite=True; storage.remember(str(p),[c]); self.assertTrue(storage.stored(str(p))[0].favorite)
    def test_queued_file_change(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.mkv"; p.write_bytes(b"1"); w=storage.Watcher(2)
            w.scan(d,0); self.assertEqual(w.scan(d,3),[str(p.resolve())]); self.assertTrue(w.is_ready(str(p),3))
            p.write_bytes(b"12"); self.assertFalse(w.is_ready(str(p),4))
    def test_hidden_partial(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/".x.tmp.mp4").write_bytes(b"1")
            w=storage.Watcher(1); w.scan(d,0); self.assertFalse(w.scan(d,5))
    def test_independent_ocr_peak(self):
        media=core.Media("synthetic",32,1920,1080,[])
        def detect(self,media,candidates,stop,progress,offsets=(-2,0,2)):
            return {16:["OCR: возможный Rampage"]} if 16 in candidates else {}
        with patch.object(core,"motion_levels",return_value=[0]*32),patch.object(core.DotaOCR,"detect",detect):
            clips=core.analyze(media,None,None,count=3,length=10,use_ocr=True,deep_ocr=True)
        self.assertEqual(len(clips),1); self.assertEqual(clips[0].category,"Событие Dota"); self.assertLess(clips[0].start,16); self.assertGreater(clips[0].end,16)
    def test_demo(self):
        with tempfile.TemporaryDirectory() as d:
            p=demo.create(Path(d)/"demo.mkv"); m=core.probe(p)
            self.assertEqual(len(m.audio),3)
            clips=core.analyze(m,1,2,count=3,length=12)
            self.assertTrue(any(c.start<10<c.end for c in clips)); self.assertTrue(any(c.start<26<c.end for c in clips))
    def test_diagnostics(self):
        report=diagnostics.inspect(); self.assertIn("ffmpeg:",report); self.assertIn("NVENC:",report)
class MediaV02(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.d=Path(cls.tmp.name)
        p=cls.d/"sample тест.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=4","-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=4","-f","lavfi","-i","sine=frequency=880:sample_rate=48000:duration=4","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","aac",str(p)))
        cls.m=core.probe(p)
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def test_vertical_preview_size(self):
        png=core.preview_png(self.m,1,layout="fit")
        self.assertEqual(struct.unpack(">II",png[16:24]),(270,480))
    def test_subtitles_burn_and_mix(self):
        p=self.d/"vertical subtitles.mp4"
        core.export(self.m,1,2.2,p,nvenc=False,segments=[{"start":1,"end":2.2,"text":"Проверка субтитров"}],subtitles=True,mix_tracks=(0,1),fps=30)
        info=json.loads(core.run([core.binary("ffprobe"),"-v","error","-show_streams","-of","json",str(p)]))
        v=info["streams"][0]; self.assertEqual((v["width"],v["height"],v["r_frame_rate"]),(1080,1920,"30/1"))
        self.assertEqual(len([s for s in info["streams"] if s["codec_type"]=="audio"]),1)
        # Input is black. Read grayscale pixels to verify subtitles were actually drawn.
        frame=core.run(core.ffmpeg("-ss","0.5","-i",str(p),"-frames:v","1","-vf","scale=270:480,format=gray","-f","rawvideo","pipe:1"))
        self.assertGreater(sum(x>100 for x in frame),50)
        # Both 440 Hz and 880 Hz should be present after mixing.
        import array, math
        signal=array.array("h"); signal.frombytes(core.run(core.ffmpeg("-i",str(p),"-vn","-ac","1","-ar","8000","-f","s16le","pipe:1")))
        for freq in (440,880):
            power=abs(sum(x*complex(math.cos(2*math.pi*freq*i/8000),math.sin(2*math.pi*freq*i/8000)) for i,x in enumerate(signal)))/len(signal)
            self.assertGreater(power,100)
    def test_invalid_mix(self):
        with self.assertRaises(ValueError): core.export(self.m,0,1,self.d/"bad.mp4",mix_tracks=(0,0))
if __name__=="__main__": unittest.main()
