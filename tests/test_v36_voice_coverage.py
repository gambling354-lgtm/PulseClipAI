"""Experimental acoustic coverage and AST window extraction tests.
No pretrained model or real speech/emotion accuracy claim.
"""
import math
import shutil
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
import numpy as np
from pulseclip import voice_reactions as vr, neural_audio as n, core, studio_prefs

class CoverageTests(unittest.TestCase):
    def test_quieter_late_speaker_not_penalized_by_loud_match(self):
        z=np.zeros((1200,4));z[:,0]=-65
        z[:500]=[-22,.7,180,.4]
        z[700:1100]=[-43,.7,180,.4]
        for i in [900,904,908,912]:
            z[i:i+2]=[-36,.7,240,.5]
        balanced=vr.detect(z,120)
        self.assertTrue(any(89<h["time"]<93 for h in balanced),balanced)
        self.assertFalse(any(89<h["time"]<93 for h in vr.detect(z,120,sensitivity="strict")))
    def test_stationary_tone_after_prior_voice(self):
        z=np.zeros((600,4));z[:,0]=-65
        z[20:35]=[-40,.8,170,.4]
        z[300:390]=[-13,.9,220,.5]
        self.assertFalse(any(30<=h["time"]<39 for h in vr.detect(z,60)))
    def test_invalid_nonfinite_features(self):
        self.assertEqual(vr.detect([[1,2,3,float("nan")]],5),[])
        self.assertEqual(vr.detect([[1,2,3]],5),[])
    def test_budget_profiles_scale_and_bound(self):
        self.assertEqual([n.window_budget(3900,x) for x in ("fast","balanced","deep")],[40,78,156])
        self.assertEqual(n.window_budget(100000,"deep"),160)
        self.assertEqual(studio_prefs.validate({"neural_coverage":"deep"})["neural_coverage"],"deep")
        self.assertEqual(studio_prefs.validate({"neural_coverage":"invalid"})["neural_coverage"],"balanced")
    def test_long_recording_coverage_and_strong_hits(self):
        hits=[{"time":float(t),"strength":.95} for t in range(10,1000,10)]
        hits += [{"time":float(t),"strength":.4} for t in range(1200,3900,300)]
        selected=n.choose(hits,3900,40)
        self.assertEqual(len(selected),40)
        self.assertIn(10,selected)
        self.assertTrue(all(t in selected for t in range(1200,3900,300)))
        self.assertTrue(all(b-a>=7 for a,b in zip(selected,selected[1:])))
        self.assertEqual(selected,n.choose(list(reversed(hits)),3900,40))
    def test_invalid_candidates_do_not_become_edge_windows(self):
        hits=[{"time":-9,"strength":1},{"time":100,"strength":1},{"time":5,"strength":float("nan")},
              {"time":10,"strength":.4},{"time":11,"strength":None},{"time":7,"strength":0}]
        self.assertEqual(n.choose(hits,30),[10])
    def test_local_level_peaks_and_stationary_plateau(self):
        x=[-18.]*80+[-54.]*80
        x[100]=-40;x[125]=-43
        out=n.acoustic_candidates(x,160)
        self.assertEqual([h["time"] for h in out],[100.5,125.5])
        self.assertEqual(n.acoustic_candidates([-12.]*100,100),[])
    def test_voice_levels_reused_and_power_averaged(self):
        class Cache:
            def get(self,key):
                return [[-30,.7,180,.4]]*5+[[-40,.7,180,.4]]*5+[[-60,.1,180,.4]]*10
        out=n.cached_voice_levels(Cache(),0,2)
        self.assertAlmostEqual(out[0],10*math.log10((.001+.0001)/2))
        self.assertAlmostEqual(out[1],-60)
        self.assertIsNone(n.cached_voice_levels(Cache(),0,10))
    def test_ast_window_reports_actual_bounds_at_source_start(self):
        rows=[{"time":1,"labels":{"Laughter":.9}}]
        out=n.decode(rows,20)
        self.assertEqual((out[0]["start"],out[0]["end"]),(0,10))
        self.assertEqual(n.window_bounds(19,20),(14,20))

class StreamTests(unittest.TestCase):
    def test_single_pass_exact_windows_and_overlapping_samples(self):
        rate=n.RATE;duration=40
        pcm=np.arange(rate*duration,dtype=np.int32).astype("<i2").tobytes()
        blocks=[pcm[i:i+rate*2*5] for i in range(0,len(pcm),rate*2*5)]
        with tempfile.TemporaryDirectory() as d,patch.object(core,"ffmpeg",return_value=["ffmpeg"]),patch.object(core,"pipe_blocks",return_value=iter(blocks)) as pipe:
            result=n.extract_windows(core.Media("synthetic",duration,1,1,[{}]),0,[1,7,10,37],Path(d),None,lambda x:None)
            self.assertEqual(pipe.call_count,1)
            for item in result:
                a,b=n.window_bounds(item["time"],duration)
                with wave.open(item["path"],"rb") as f:
                    self.assertEqual((f.getframerate(),f.getnchannels(),f.getsampwidth()),(rate,1,2))
                    self.assertEqual(f.readframes(f.getnframes()),pcm[round(a*rate)*2:round(b*rate)*2])
    def test_truncated_decode_is_error(self):
        with tempfile.TemporaryDirectory() as d,patch.object(core,"ffmpeg",return_value=[]),patch.object(core,"pipe_blocks",return_value=iter([bytes(n.RATE*2)])):
            with self.assertRaises(core.MediaError):
                n.extract_windows(core.Media("synthetic",20,1,1,[{}]),0,[15],Path(d),None,lambda x:None)
    def test_cancellation_closes_partial_files(self):
        stop=threading.Event()
        def blocks():
            yield bytes(n.RATE*2*5)
            stop.set()
            yield bytes(n.RATE*2*5)
        with tempfile.TemporaryDirectory() as d,patch.object(core,"ffmpeg",return_value=[]),patch.object(core,"pipe_blocks",return_value=blocks()):
            with self.assertRaises(core.Cancelled):
                n.extract_windows(core.Media("synthetic",20,1,1,[{}]),0,[3,10],Path(d),stop,lambda x:None)
            for p in Path(d).glob("*.wav"):p.unlink()
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg unavailable")
    def test_delayed_audio_track_uses_recording_clock(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"delayed.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=s=160x90:r=1:d=12",
                "-itsoffset",3,"-f","lavfi","-i","sine=frequency=431:sample_rate=16000:duration=5",
                "-map","0:v","-map","1:a","-c:v","libx264","-threads",2,"-c:a","pcm_s16le",src),None)
            m=core.probe(src)
            result=n.extract_windows(m,0,[1],root,None,lambda p:None)
            with wave.open(result[0]["path"],"rb") as f:
                samples=np.frombuffer(f.readframes(f.getnframes()),dtype="<i2")
            self.assertEqual(len(samples),10*n.RATE)
            self.assertTrue(np.all(samples[:2*n.RATE]==0))
            self.assertGreater(np.max(np.abs(samples[4*n.RATE:6*n.RATE])),100)
            self.assertTrue(np.all(samples[9*n.RATE:]==0))
    @unittest.skipUnless(shutil.which("ffmpeg"),"FFmpeg unavailable")
    def test_real_decode_windows_match_aligned_reference(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"audio.wav"
            rng=np.random.default_rng(42);pcm=rng.integers(-3000,3000,8000*32,dtype=np.int16)
            with wave.open(str(src),"wb") as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(pcm.astype("<i2").tobytes())
            m=core.Media(str(src),35,1,1,[{}])
            ref=core.run(core.ffmpeg("-i",src,"-map","0:a:0","-vn","-ac","1","-af","aresample=16000:async=1:first_pts=0,apad=whole_dur=35","-t",35,"-ar",16000,"-f","s16le","pipe:1"),None)
            result=n.extract_windows(m,0,[1,14,23,34],root,None,lambda x:None)
            for item in result:
                a,b=n.window_bounds(item["time"],m.duration)
                with wave.open(item["path"],"rb") as f:
                    self.assertEqual(f.readframes(f.getnframes()),ref[round(a*n.RATE)*2:round(b*n.RATE)*2])

if __name__=="__main__":unittest.main()
