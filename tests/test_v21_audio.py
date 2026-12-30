import os, math, tempfile, shutil, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,loudness,storage,quality

class LoudnessMath(unittest.TestCase):
    def test_parser_and_silence(self):
        m=loudness.parse_measurement('noise\n{"input_i":"-inf","input_tp":"-inf","input_lra":"0.00"}')
        self.assertIsNone(m["integrated_lufs"])
        self.assertEqual(loudness.gain_for(m,"-14")["gain_db"],0)
        with self.assertRaises(ValueError):loudness.parse_measurement("not a meter")
    def test_bounds(self):
        for i,p,t,result in [(-23,-10,"-16",7),(-30,-8,"-14",6),(-39,-30,"-14",12),(-6,-1,"-16",-10),(-60,-40,"-14",0)]:
            self.assertEqual(loudness.gain_for({"integrated_lufs":i,"true_peak_dbtp":p},t)["gain_db"],result)
        with self.assertRaises(ValueError):loudness.gain_for({},"-1")
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            self.assertEqual(storage.settings()["loudness_target"],"off")
            storage.save_settings({"loudness_target":"-16","qc_loudness":True})
            self.assertTrue(storage.settings()["qc_loudness"]);self.assertEqual(storage.settings()["loudness_target"],"-16")
            storage.save_settings({"loudness_target":"bad"})
            self.assertEqual(storage.settings()["loudness_target"],"off")

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealLoudness(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.src=self.root/"source.mkv"
        # Original sine diagnostics, with louder second track and a quiet section.
        g="0.07*sin(2*PI*440*t)*between(t,0,4)+0.4*sin(2*PI*440*t)*between(t,4.01,8)"
        mic="0.05*sin(2*PI*880*t)*between(t,0,4)+0.25*sin(2*PI*880*t)*between(t,4.01,8)"
        core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=12","-f","lavfi","-i",f"aevalsrc='{g}':s=48000:d=12","-f","lavfi","-i",f"aevalsrc='{mic}':s=48000:d=12","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-preset","ultrafast","-c:a","pcm_s16le",self.src))
        self.m=core.probe(self.src)
    def test_two_levels_and_silence(self):
        results=[]
        for i,(a,b) in enumerate([(0,4),(4,8),(8,12)]):
            p=self.root/f"normalized{i}.mp4";logs=[]
            core.export(self.m,a,b,p,audio_track=0,nvenc=False,mix_tracks=(0,1),audio_profile="speech",mic_track=1,resolution="720",fps=30,quality="fast",loudness_target="-16",log=logs.append)
            met=loudness.measure(p,0,b-a);results.append(met)
            self.assertTrue(any("LUFS:" in l for l in logs))
        self.assertAlmostEqual(results[0]["integrated_lufs"],-16,delta=1)
        self.assertAlmostEqual(results[1]["integrated_lufs"],-16,delta=1)
        self.assertLess(results[0]["true_peak_dbtp"],0)
        self.assertIsNone(results[2]["integrated_lufs"])
    def test_single_track_and_qc(self):
        p=self.root/"single.mp4"
        core.export(self.m,4,8,p,audio_track=1,nvenc=False,resolution="720",fps=30,quality="fast",loudness_target="-18")
        r=quality.inspect(p,measure_loudness=True)
        self.assertNotEqual(r["status"],"error")
        self.assertAlmostEqual(r["metrics"]["integrated_lufs"],-18,delta=1)
        self.assertIn("LUFS:",quality.format_report({"summary":{r["status"]:1,**{k:0 for k in ("ok","warning","error") if k!=r["status"]}},"files":[r]}))
    def test_cancel_and_failure_no_output(self):
        stop=threading.Event();stop.set()
        with self.assertRaises(core.Cancelled):loudness.measure(self.src,0,4,stop=stop)
        p=self.root/"no.mp4"
        with patch.object(loudness,"measure",side_effect=ValueError("test")):
            with self.assertRaises(core.MediaError):core.export(self.m,0,4,p,nvenc=False,loudness_target="-16")
        self.assertFalse(p.exists())
        self.assertFalse(list(self.root.glob(".*.tmp.mp4")))
