import array, json, math, tempfile, time, unittest, sys
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, features, replay
class FeatureReplay(unittest.TestCase):
    def test_audio_burst(self):
        flat=array.array("h",[100]*8000);burst=array.array("h",[100]*7000+[2000]*1000)
        self.assertGreater(features.audio_db(burst),features.audio_db(flat)+15)
    def test_scene_flash_reduced(self):
        blank=bytes(2304);flash=bytes([200])*2304
        self.assertLess(features.frame_change(blank,flash),100)
        patchframe=bytearray(blank)
        for y in range(5,30):
            for x in range(12,48):patchframe[y*64+x]=200
        self.assertGreater(features.frame_change(blank,bytes(patchframe)),50)
    def test_replay_offset_and_player(self):
        data={"players":[{"kills_log":[{"time":4,"key":"A"}]},{"kills_log":[{"time":10,"key":"B"}]}],"teamfights":[{"start":15,"end":19}],"objectives":[{"type":"CHAT_MESSAGE_ROSHAN_KILL","time":60}]}
        result=replay.extract(data,50,5,1)
        self.assertEqual([x["time"] for x in result],[15,22])
        self.assertTrue(all(x["source"]=="replay" for x in result));self.assertIn("B",result[0]["label"])
    def test_replay_quiet_event(self):
        markers=replay.extract({"events":[{"time":8,"label":"quiet"}]},20,2)
        m=core.Media("unused",20,640,360,[])
        with patch.object(core,"motion_levels",return_value=[0]*20):
            c=core.analyze(m,count=3,length=8,markers=markers)[0]
        self.assertEqual(c.category,"Событие матча");self.assertEqual(c.anchor,10)
    def test_timeout(self):
        start=time.monotonic()
        with self.assertRaises(core.MediaError):core.run([sys.executable,"-c","import time;time.sleep(10)"],timeout=.1)
        self.assertLess(time.monotonic()-start,3)
    def test_nvdec_fallback(self):
        m=core.Media("unused",1,640,360,[]);calls=[]
        def pipe(args,block,stop=None):
            calls.append(args)
            if "-hwaccel" in args:raise core.MediaError("GPU absent")
            yield bytes(2304);yield bytes(2304)
        with patch.object(core,"pipe_blocks",pipe):
            l=core.motion_levels(m,gpu=True,log=lambda x:None)
        self.assertEqual(l,[0]);self.assertEqual(len(calls),2);self.assertNotIn("-hwaccel",calls[1])
    def test_fractional_marker(self):
        m=core.Media("unused",20,640,360,[])
        with patch.object(core,"motion_levels",return_value=[0]*20):
            c=core.analyze(m,None,None,count=3,length=8,markers=[{"time":8.35,"label":"x"}])[0]
        self.assertEqual(c.anchor,8.35)

class RenderV04(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.d=Path(cls.tmp.name)
        p=cls.d/"white.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=white:s=320x180:r=30:d=2","-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=2","-f","lavfi","-i","sine=frequency=880:sample_rate=48000:duration=2","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","aac",str(p)))
        cls.m=core.probe(p)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_fade_mix(self):
        p=self.d/"fade.mp4";core.export(self.m,0,1.5,p,"fit",0,False,mix_tracks=(0,1),fps=30,quality="fast",fade=True)
        def brightness(at):
            frame=core.run(core.ffmpeg("-ss",str(at),"-i",str(p),"-frames:v","1","-vf","scale=64:64,format=gray","-f","rawvideo","pipe:1"))
            return sum(frame)/len(frame)
        self.assertLess(brightness(.03),90);self.assertGreater(brightness(.7),200)
    def test_preview_fits_window(self):
        import struct
        frame=core.preview_png(self.m,.5,layout="fit",max_width=200,max_height=300)
        w,h=struct.unpack(">II",frame[16:24]);self.assertLessEqual(w,200);self.assertLessEqual(h,300)
    def test_gpu_fallback_actual(self):
        levels=core.motion_levels(self.m,gpu=True,log=lambda s:None)
        self.assertGreaterEqual(len(levels),1)
    def test_invalid_export_extension(self):
        with self.assertRaises(ValueError):core.export(self.m,0,1,self.d/"invalid.avi")


class CaptionsEditor(unittest.TestCase):
    def test_edit_line_absolute(self):
        from pulseclip import editing
        out=editing.parse_caption_lines("0 | 1.5 | Привет\n2,0 | 3,0 | Текст | с чертой",10,14)
        self.assertEqual(out[0]["start"],10);self.assertEqual(out[1]["end"],13)
        self.assertIn("с чертой",out[1]["text"]);self.assertIn("0.00 | 1.50",editing.editable_captions(out,10,14))
    def test_invalid_caption_time(self):
        from pulseclip import editing
        with self.assertRaises(ValueError):editing.parse_caption_lines("0 | 8 | x",0,3)


class SettingsAndEdits(unittest.TestCase):
    def test_invalid_settings_recover(self):
        from pulseclip import storage
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            (Path(d)/"settings.json").write_text(json.dumps({"count":-5,"layout":[],"fps":"999","cache":True,"mic_gain":"nan"}))
            cfg=storage.settings();self.assertEqual(cfg["count"],30);self.assertEqual(cfg["layout"],"fit");self.assertEqual(cfg["fps"],"60");self.assertTrue(cfg["cache"]);self.assertEqual(cfg["mic_gain"],"1.0")
    def test_edited_caption_survives(self):
        from pulseclip import storage
        old=core.Clip(0,10,20,[],segments=[{"start":2,"end":3,"text":"edited"}],captions_edited=True)
        new=core.Clip(1,11,40,[],segments=[{"start":2,"end":3,"text":"raw"}])
        storage.preserve_edits([new],[old]);self.assertEqual(new.transcript,"edited");self.assertTrue(new.captions_edited)

if __name__=="__main__":unittest.main()
