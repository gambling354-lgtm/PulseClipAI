import random, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, editing, focus, framing, storage

class SmartFocus(unittest.TestCase):
    def test_motion_flash_and_pan(self):
        a=bytes(2304);b=bytearray(a)
        for y in range(8,24):
            for x in range(47,55):b[y*64+x]=220
        pos,conf=focus.compensated_activity(a,b)
        self.assertGreater(pos,.75);self.assertGreater(conf,.2)
        self.assertEqual(focus.compensated_activity(a,bytes([200])*2304,.7),(.7,0.))
        # Pattern translated by 2x1 pixels: no false target after alignment.
        r=random.Random(82);src=bytes(r.randrange(20,180) for _ in range(2304));shift=bytearray(2304)
        for y in range(1,36):
            for x in range(2,64):shift[y*64+x]=src[(y-1)*64+x-2]
        self.assertLess(focus.compensated_activity(src,shift)[1],.07)
        self.assertTrue(all(x>.7 for _,x in focus.smart_path([a,b,a,b])))
    def test_bounded_velocity_and_hud(self):
        a=bytes(2304);left=bytearray(a);right=bytearray(a);hud=bytearray(a)
        for y in range(10,25):
            for x in range(9,17):left[y*64+x]=230
            for x in range(48,56):right[y*64+x]=230
        for y in range(30,36):
            for x in range(64):hud[y*64+x]=230
        self.assertEqual(focus.compensated_activity(a,hud),(.5,0.))
        pts=focus.smart_path([a,left,a,left,a,right,a,right,a,right],.5)
        self.assertTrue(all(.12<=x<=.88 for _,x in pts))
        self.assertTrue(all(abs(x-y)<=.0850001 for (_,x),(_,y) in zip(pts,pts[1:])))
    def test_layout_and_defaults(self):
        c=core.Clip(0,2,70,[],framing=framing.settings("smart_dual",(1,.5)))
        self.assertEqual(framing.resolve(c,"fit"),("smart_dual",(1.,.5)))
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            storage.save_settings({"layout":"smart_dual","brand":"PulsePC73"})
            cfg=storage.settings();self.assertEqual(cfg["layout"],"smart_dual");self.assertFalse(cfg["auto_title"]);self.assertEqual(cfg["brand"],"PulsePC73")

class BrandingTests(unittest.TestCase):
    def test_safe_ass_and_title(self):
        c=core.Clip(0,1,80,[],category="Реакция / звук?")
        self.assertEqual(editing.suggested_title(c),"Реакция в катке")
        c.title="Мой заголовок";self.assertEqual(editing.suggested_title(c),c.title)
        c.title="";c.title_edited=True;self.assertEqual(editing.suggested_title(c),"")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"cap.ass"
            self.assertEqual(editing.write_ass(p,[],0,2,brand="Test {\\pos(0,0)}"),1)
            text=p.read_text(encoding="utf-8-sig");self.assertIn("Brand,,0,0,0,,Test (／pos(0,0))",text)
            self.assertIn("0:00:02.00,Brand",text)
            self.assertLessEqual(len(editing.clean_brand("x"*100)),32)

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealSmartDual(unittest.TestCase):
    def test_render_tracking_overview_and_brand(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mp4";out=root/"out.mp4";clean=root/"clean.mp4"
            # Left static green marker, right intermittent red action. Original diagnostic shapes.
            filt="drawbox=x=20:y=120:w=65:h=70:color=lime:t=fill,drawbox=x=500:y=100:w=80:h=100:color=red:t=fill:enable='between(t,0.5,1.3)+between(t,2,2.8)'"
            core.run(core.ffmpeg("-f","lavfi","-i","color=black:size=640x360:rate=30:duration=3","-vf",filt,"-c:v","libx264",src))
            m=core.probe(src);pts=core.focus_points(m,0,3,smart=True)
            self.assertGreater(pts[0][1],.7,pts)
            core.export(m,0,3,out,"smart_dual",None,False,resolution="720",fps=30,quality="fast",brand="PULSE TEST",verify_decode=True)
            core.export(m,0,3,clean,"smart_dual",None,False,resolution="720",fps=30,quality="fast")
            self.assertEqual((core.probe(out).width,core.probe(out).height),(720,1280))
            def frame(path,at,region):
                return core.run(core.ffmpeg("-ss",str(at),"-i",path,"-frames:v","1","-vf",f"crop={region},format=rgb24","-f","rawvideo","pipe:1"))
            def count(raw,channel):
                return sum(raw[i+channel]>130 and raw[i+channel]>max(raw[i+(channel+1)%3],raw[i+(channel+2)%3])+70 for i in range(0,len(raw),3))
            top=frame(out,.8,"720:620:0:110");bottom=frame(out,.8,"720:400:0:755")
            self.assertGreater(count(top,0),1000);self.assertLess(count(top,1),50)
            self.assertGreater(count(bottom,1),100);self.assertGreater(count(bottom,0),100)
            brand=frame(out,2.5,"500:120:0:1070");none=frame(clean,2.5,"500:120:0:1070")
            self.assertGreater(sum(abs(a-b)>45 for a,b in zip(brand,none)),100)
    def test_manual_bypasses_auto(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"in.mp4";out=Path(d)/"out.mp4"
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=1","-c:v","libx264",src))
            m=core.probe(src)
            with patch.object(core,"focus_points",side_effect=AssertionError):
                core.export(m,0,.8,out,"smart_dual",None,False,resolution="720",fps=30,quality="fast",position=(0,.5))
            self.assertTrue(out.exists())

class EmbeddedChapters(unittest.TestCase):
    def test_parser(self):
        from pulseclip import markers
        x=markers.chapter_markers([{"start_time":"1.25","tags":{"title":"Moment"}},{"start_time":"1.25","tags":{"title":"Moment"}},{"start_time":"nan"},{"start_time":"999"}],10)
        self.assertEqual(len(x),1);self.assertEqual(x[0]["time"],1.25);self.assertIn("Moment",x[0]["label"])
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_actual_mkv_chapters_and_analysis(self):
        from pulseclip import markers
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"chapters.mkv";meta=root/"chapters.txt"
            meta.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=4000\nEND=6000\ntitle=Manual highlight\n",encoding="utf-8")
            core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=8","-f","ffmetadata","-i",meta,"-map","0:v","-map_chapters","1","-c:v","libx264",src))
            m=core.probe(src);hits=markers.embedded(m)
            self.assertEqual(hits[0]["time"],4)
            self.assertEqual(core.analyze(m,None,None,count=2,length=3,min_score=90),[])
            trace={};c=core.analyze(m,None,None,count=2,length=3,min_score=90,use_chapters=True,trace=trace.update)
            self.assertEqual(len(c),1);self.assertEqual(c[0].category,"Ручная метка")
            self.assertTrue(c[0].start<=4<=c[0].end);self.assertEqual(trace["chapters"],hits)
