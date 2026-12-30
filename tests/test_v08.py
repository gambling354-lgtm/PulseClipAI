import tempfile,unittest,math
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,events,editing,review,storage

class EventTests(unittest.TestCase):
    def test_patterns_and_priority(self):
        labels=events.classify("D0TA RAMPAGE! ULTRA KILL")
        self.assertEqual(labels,["OCR: возможный Rampage"])
        self.assertGreater(events.strength(labels),events.strength(events.classify("double kill")))
        self.assertEqual(events.classify("rampages rampageX godlikeness Roshan"),[])
        self.assertEqual(events.classify("TR1PLE K1LL"),["OCR: возможный Triple Kill"])
        self.assertIn("OCR: возможное убийство Рошана",events.classify("ROSHAN HAS BEEN KILLED"))
        self.assertIn("OCR: возможная первая кровь",events.classify("Первая кровь"))
    def test_repeat_and_anchor(self):
        label="OCR: возможный Rampage"
        observations=[{"time":i,"labels":[label]} for i in [3,5,7,18]]
        rows=events.consolidate(observations)
        self.assertEqual(len(rows),2)
        self.assertEqual((rows[0]["time"],rows[0]["last"],rows[0]["count"]),(3,7,3))
        self.assertEqual(events.anchor_for(6,[label],rows,4),3)
        self.assertEqual(events.anchor_for(19,[label],rows,4),18)
    def test_sweep_limit(self):
        a=events.sweep_points(7200,2)
        self.assertLessEqual(len(a),360);self.assertGreaterEqual(a[-1],7180)
        self.assertEqual(events.sweep_points(10,2),[0,2,4,6,8])
    def test_actual_banner_ocr_and_short_quiet_event(self):
        try:core.binary("tesseract")
        except core.MediaError as e:self.skipTest(str(e))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"banner.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=640x360:r=30:d=10","-vf","drawtext=text=RAMPAGE:fontcolor=white:fontsize=62:x=(w-tw)/2:y=35:enable='between(t,4,6.1)'","-c:v","libx264","-preset","ultrafast",str(p)))
            m=core.probe(p);trace={}
            with patch.object(core,"motion_levels",return_value=[0]*10):
                clips=core.analyze(m,None,None,count=3,length=4,use_ocr=True,deep_ocr=True,ocr_region="banner",ocr_step=2,trace=trace.update)
            self.assertTrue(clips,trace)
            self.assertEqual(clips[0].category,"Событие Dota")
            self.assertAlmostEqual(clips[0].anchor,4,delta=.1)
            hits=trace["events"];self.assertEqual(len(hits),1);self.assertEqual(hits[0]["count"],2)
            self.assertGreaterEqual(clips[0].score,40)

class PresentationTests(unittest.TestCase):
    def test_title_and_caption_styles(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"cap.ass"
            n=editing.write_ass(p,[{"start":0,"end":1,"text":"caption"}],0,4,title="Hook {\\an9}",title_duration=2,caption_position="top")
            self.assertEqual(n,2)
            text=p.read_text(encoding="utf-8-sig")
            self.assertIn("Hook (／an9)",text)
            self.assertIn("Dialogue: 1,0:00:00.00,0:00:02.00,Hook",text)
            self.assertIn(",8,95,140,420,1",text)
            self.assertEqual(len(editing.clean_title("a"*120)),80)
    def test_title_preservation(self):
        old=core.Clip(1,4,40,[],title="My hook",title_edited=True)
        other=core.Clip(10,12,30,[],title="Other",title_edited=True)
        found=storage.preserve_edits([core.Clip(1,4,60,[])],[old,other])
        self.assertEqual(found[0].title,"My hook");self.assertEqual(found[1].title,"Other")
    def test_review_categories(self):
        clips=[core.Clip(0,1,1,[],category="Событие матча"),core.Clip(2,3,2,[],category="Реакция / юмор?"),core.Clip(4,5,3,[],category="Звуковое совпадение")]
        self.assertEqual(review.visible(clips,"Игровые события")[0][0],0)
        self.assertEqual(review.visible(clips,"Реакции")[0][0],1)
        self.assertEqual(review.visible(clips,"Звуковые совпадения")[0][0],2)
    def test_actual_dual_title_render_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"out.mp4"
            # Original diagnostic image: entirely black apart from two colored edge boxes.
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=3","-vf","drawbox=x=0:y=50:w=40:h=80:color=red:t=fill,drawbox=x=280:y=50:w=40:h=80:color=blue:t=fill","-c:v","libx264",str(src)))
            m=core.probe(src)
            core.export(m,0,3,out,layout="dual",audio_track=None,nvenc=False,quality="fast",fps=30,resolution="720",title="TEST HOOK",title_duration=1)
            rendered=core.probe(out);self.assertEqual((rendered.width,rendered.height),(720,1280))
            def frame(at):
                return core.run(core.ffmpeg("-ss",str(at),"-i",out,"-frames:v","1","-vf","scale=108:192,format=gray","-f","rawvideo","pipe:1"))
            a,b=frame(.3),frame(2)
            self.assertEqual(len(a),108*192);self.assertEqual(len(b),108*192)
            # Top title area: text is visibly encoded during hook; disappears afterwards.
            self.assertGreater(sum(a[:108*28]),sum(b[:108*28])+1500)
            # Lower full-game view contains edge content missing from the upper crop.
            self.assertNotEqual(b[145*108+5],b[145*108+53])
            self.assertTrue(core.preview_png(m,1,layout="dual").startswith(b"\x89PNG"))
    def test_montage_reencodes_after_simulated_gpu_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"montage.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=3","-c:v","libx264",str(src)))
            m=core.probe(src);clips=[core.Clip(0,1,50,[]),core.Clip(1,2,60,[])]
            original=core.export;calls=[]
            def simulated(media,start,end,dest,layout,audio_track,nvenc,*args,**kwargs):
                calls.append((Path(dest).name,nvenc))
                original(media,start,end,dest,layout,audio_track,False,*args,**kwargs)
                return "h264_nvenc" if len(calls)==1 else "libx264"
            with patch.object(core,"export",side_effect=simulated):
                core.export_montage(m,clips,out,audio_track=None,nvenc=True,quality="fast",fps=30,resolution="720")
            self.assertEqual(calls,[("part_000.mp4",True),("part_001.mp4",True),("part_000.mp4",False)])
            self.assertEqual(core.probe(out).fps,30)
            self.assertAlmostEqual(core.probe(out).duration,2,delta=.1)
    def test_export_rejects_bad_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"out.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-c:v","libx264",str(src)))
            m=core.probe(src);actual=core.probe
            def bad(path,stop=None):
                rendered=actual(path,stop);rendered.fps=1;return rendered
            with patch.object(core,"probe",side_effect=bad):
                with self.assertRaises(core.MediaError):core.export(m,0,1,out,audio_track=None,nvenc=False,quality="fast",fps=30,resolution="720")
            self.assertFalse(out.exists());self.assertEqual(list(root.glob(".*.tmp.mp4")),[])
    def test_settings_new_modes(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            storage.save_settings({"ocr_region":"banner","ocr_step":"2","layout":"dual","title_duration":"5","caption_position":"middle"})
            cfg=storage.settings();self.assertEqual(cfg["layout"],"dual");self.assertEqual(cfg["ocr_step"],"2");self.assertEqual(cfg["caption_position"],"middle")

if __name__=="__main__":unittest.main()
