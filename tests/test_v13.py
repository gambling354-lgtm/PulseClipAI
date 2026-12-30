import math, shutil, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import audioscan, core, episodes, storage
from pulseclip.cache import FeatureCache

class FastAudioFallback(unittest.TestCase):
    def test_fallback_and_cancel(self):
        m=core.Media("unused",20,320,180,[{},{}])
        logs=[]
        with patch.object(audioscan,"cached_scan",side_effect=core.MediaError("join failed")),patch.object(core,"audio_levels",side_effect=[[-70.]*20,[-70.]*20]) as c,patch.object(core,"mic_envelope",return_value=[-70.]*160),patch.object(core,"motion_levels",return_value=[0.]*20):
            self.assertEqual(core.analyze(m,0,1,fast_audio=True,detect_episodes=True,log=logs.append),[])
            self.assertEqual(c.call_count,2);self.assertTrue(any("отдельные дорожки" in l for l in logs))
        with patch.object(audioscan,"cached_scan",side_effect=core.Cancelled),patch.object(core,"audio_levels",side_effect=AssertionError):
            with self.assertRaises(core.Cancelled):core.analyze(m,0,1,fast_audio=True)
    def test_new_defaults(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            self.assertTrue(storage.settings()["fast_audio"])
            storage.save_settings({"fast_audio":False});self.assertFalse(storage.settings()["fast_audio"])

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealFastAudio(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.src=self.root/"obs.mkv"
        # Independent artificial signals, mic delayed by 2 seconds and ends early.
        g="0.35*sin(2*PI*440*t)*between(t,2,4)"
        m="0.45*sin(2*PI*880*t)*(between(t,4,4.35)+between(t,4.55,4.9)+between(t,5.1,5.45))"
        core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=12","-f","lavfi","-i",f"aevalsrc='{g}':s=8000:d=12","-itsoffset","2","-f","lavfi","-i",f"aevalsrc='{m}':s=8000:d=8","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",self.src),None)
        self.m=core.probe(self.src)
    def test_joint_alignment_no_crosstalk(self):
        data,env=audioscan.scan(self.m,[0,1],1)
        self.assertEqual(len(data[0]),12);self.assertEqual(len(data[1]),12);self.assertEqual(len(env),96)
        self.assertTrue(2<=max(range(12),key=lambda i:data[0][i])<=4)
        self.assertTrue(6<=max(range(12),key=lambda i:data[1][i])<=7)
        self.assertLess(data[1][2],-65);self.assertLess(data[0][6],-65)
        self.assertLess(data[1][-1],-65)
        self.assertTrue(any(6<=h["time"]<8 for h in episodes.acoustic(env,12)))
        for track in (0,1):
            sequential=core.audio_levels(self.m,track)
            for x,y in zip(data[track],sequential):self.assertAlmostEqual(x,y,delta=.15)
        reverse,_=audioscan.scan(self.m,[1,0])
        self.assertEqual(data,reverse)
    def test_cache_and_one_track(self):
        fc=FeatureCache(self.root/"cache",self.src)
        data,env=audioscan.cached_scan(self.m,[0,1],1,fc)
        with patch.object(audioscan,"scan",side_effect=AssertionError):
            self.assertEqual(audioscan.cached_scan(self.m,[0,1],1,fc),(data,env))
        one,one_env=audioscan.scan(self.m,[1],1)
        self.assertEqual(one[1],data[1]);self.assertEqual(one_env,env)
        stop=threading.Event();stop.set()
        with self.assertRaises(core.Cancelled):audioscan.scan(self.m,[0,1],1,stop)
    def test_real_analysis(self):
        logs=[]
        with patch.object(core,"audio_levels",side_effect=AssertionError),patch.object(core,"mic_envelope",side_effect=AssertionError):
            c=core.analyze(self.m,0,1,count=4,length=4,fast_audio=True,detect_episodes=True,log=logs.append)
        self.assertTrue(any(x.score_details["acoustic_points"]>0 for x in c));self.assertTrue(any("один проход" in l for l in logs))

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class QualityTests(unittest.TestCase):
    def test_quality_batch_and_failures(self):
        from pulseclip import quality
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);good=root/"good.mp4";black=root/"black.mp4";bad=root/"bad.mp4";wrong=root/"wrong.mp4"
            # Original diagnostic patterns; not game footage.
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=720x1280:rate=30:duration=2","-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=2","-c:v","libx264","-preset","ultrafast","-threads","2","-c:a","aac",good))
            core.run(core.ffmpeg("-f","lavfi","-i","color=black:size=720x1280:rate=30:duration=2","-f","lavfi","-i","anullsrc=r=48000:cl=mono","-t","2","-c:v","libx264","-preset","ultrafast","-threads","2","-c:a","aac",black))
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=1","-c:v","libx264",wrong))
            bad.write_bytes(good.read_bytes()[:len(good.read_bytes())//2])
            report=quality.batch([good,black,bad,wrong,root/"missing.mp4"])
            self.assertEqual(report["summary"],{"ok":1,"warning":1,"error":3},report)
            self.assertTrue(report["files"][0]["metrics"]["decoded"])
            self.assertGreater(report["files"][1]["metrics"]["black_ratio"],.95)
            self.assertGreater(report["files"][1]["metrics"]["quiet_audio_ratio"],.95)
            result=quality.save_report(report,root/"qc.json");self.assertTrue(result.exists())
            with self.assertRaises(ValueError):quality.save_report(report,result)
            self.assertNotIn(str(root),result.read_text())
            stop=threading.Event();stop.set()
            with self.assertRaises(core.Cancelled):quality.batch([good],stop)
    def test_decode_error_even_when_probe_works(self):
        from pulseclip import quality
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"faststart.mp4"
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=720x1280:rate=30:duration=2","-c:v","libx264","-preset","ultrafast","-threads","2","-movflags","+faststart",src))
            # The moov metadata is intact; truncate media payload.
            with src.open("r+b") as f:f.truncate(src.stat().st_size//2)
            self.assertEqual(core.probe(src).width,720)
            report=quality.inspect(src)
            self.assertEqual(report["status"],"error",report)

class ExportPreflight(unittest.TestCase):
    def test_low_disk(self):
        with patch.object(core.shutil,"disk_usage",return_value=shutil._ntuple_diskusage(100,99,1)):
            with self.assertRaises(core.MediaError):core.ensure_free_space(".")
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_strict_verification_failure_never_publishes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mp4";out=root/"out.mp4"
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=2","-c:v","libx264",src))
            m=core.probe(src)
            with patch.object(core,"verify_render",side_effect=core.MediaError("decode rejected")) as v:
                with self.assertRaises(core.MediaError):
                    core.export(m,0,1.5,out,audio_track=None,nvenc=False,resolution="720",fps=30,quality="fast",verify_decode=True)
                self.assertEqual(v.call_count,1);self.assertFalse(out.exists());self.assertEqual(list(root.glob("*.tmp.mp4")),[])
            core.export(m,0,1.5,out,audio_track=None,nvenc=False,resolution="720",fps=30,quality="fast",verify_decode=True)
            self.assertTrue(out.exists())
