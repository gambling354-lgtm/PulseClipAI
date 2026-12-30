import array, math, shutil, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, episodes, review, storage, trackroles

class TrackRoleTests(unittest.TestCase):
    def test_standard_and_reordered(self):
        def t(*names):return trackroles.suggest([{"title":x} for x in names])
        self.assertEqual((t("Track 1","Track 2")["game"],t("Track 1","Track 2")["mic"]),(0,1))
        self.assertEqual((t("Track 1","Track 2","Track 3")["game"],t("Track 1","Track 2","Track 3")["mic"]),(1,2))
        r=t("Microphone","Game","Master");self.assertEqual((r["game"],r["mic"],r["audio"]),(1,0,2));self.assertFalse(r["inferred"])
        r=t("Микрофон","Рабочий стол");self.assertEqual((r["game"],r["mic"],r["audio"]),(1,0,1))
    def test_no_guess_between_explicit_roles(self):
        r=trackroles.suggest([{"title":"Game + Mic"},{"title":"Микрофон"}])
        self.assertIsNone(r["game"]);self.assertEqual(r["audio"],0)
        self.assertIsNone(trackroles.suggest([])["audio"])
        r=trackroles.suggest([{"title":"Микрофон"}]);self.assertEqual(r["mic"],0);self.assertIsNone(r["game"])

class EpisodeTests(unittest.TestCase):
    def test_sustained_correlated_not_single_or_flat(self):
        g=[0.]*90;v=g.copy()
        g[10]=v[10]=1.;g[30:38]=[.9]*8;v[30:38]=[.8]*8
        g[50:60]=[1.]*10
        hits=episodes.combat(g,v,90)
        self.assertEqual(len(hits),1);self.assertTrue(30<=hits[0]["time"]<38)
        self.assertEqual(episodes.combat([.9]*90,[.9]*90,90),[])
        self.assertEqual(episodes.combat(g,[],90),[])
    def test_acoustic_variety(self):
        x=[-60.]*240
        for i in [100,104,108]:x[i:i+3]=[-18.]*3
        hits=episodes.acoustic(x,30)
        self.assertEqual(len(hits),1);self.assertTrue(12<=hits[0]["time"]<15)
        self.assertIn("Повторяющиеся",hits[0]["label"])
        y=[-60.]*240;y[100]=-10.
        self.assertEqual(episodes.acoustic(y,30),[])
        self.assertEqual(episodes.acoustic([-12.]*240,30),[])
        z=[-60.]*240;z[100:112]=[-12.]*12
        self.assertEqual(len(episodes.acoustic(z,30)),1)
    def test_analysis_and_audit(self):
        m=core.Media("unused.mkv",60,320,180,[{},{}])
        game=[-70.]*60;motion=[0.]*60;mic=[-70.]*60;micro=[-60.]*480
        game[20:27]=[-8.]*7;motion[20:27]=[60.]*7
        for i in [340,344,348]:micro[i:i+3]=[-15.]*3
        trace={};audit=[]
        with patch.object(core,"audio_levels",side_effect=[game,mic]),patch.object(core,"motion_levels",return_value=motion),patch.object(core,"mic_envelope",return_value=micro):
            c=core.analyze(m,0,1,6,6,min_score=5,detect_episodes=True,trace=trace.update,audit=audit.extend)
        self.assertTrue(trace["episodes"]);self.assertTrue(trace["acoustic"])
        self.assertTrue(any(x.score_details["combat_points"]>0 for x in c))
        self.assertTrue(any(x.score_details["acoustic_points"]>0 for x in c))
        self.assertTrue(review.visible(c,"Игровые эпизоды"));self.assertTrue(review.visible(c,"Реакции"))
        self.assertTrue(any(x["details"]["acoustic_points"]>0 for x in audit))
    def test_duplicate_track_never_acoustic_decodes(self):
        m=core.Media("unused",20,320,180,[{}])
        with patch.object(core,"audio_levels",return_value=[-60]*20),patch.object(core,"motion_levels",return_value=[0]*20),patch.object(core,"mic_envelope",side_effect=AssertionError):
            self.assertEqual(core.analyze(m,0,0,detect_episodes=True),[])
    def test_settings_migration(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            storage.save_settings({"count":5});self.assertTrue(storage.settings()["detect_episodes"])
            storage.save_settings({"detect_episodes":False});self.assertFalse(storage.settings()["detect_episodes"])

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealAcousticTests(unittest.TestCase):
    def test_delayed_audio_export_sync(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"delayed.mkv"
            core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=4","-f","lavfi","-i","anullsrc=r=8000:cl=mono","-itsoffset","2","-f","lavfi","-i","sine=frequency=440:sample_rate=8000:duration=2","-t","4","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",src),None)
            m=core.probe(src)
            for mix in (None,(0,1)):
                out=root/f"export_{bool(mix)}.mp4"
                core.export(m,.5,3.5,out,"fit",1,False,mix_tracks=mix,resolution="720",fps=30,quality="fast")
                raw=core.run(core.ffmpeg("-i",out,"-vn","-ac","1","-ar","8000","-f","s16le","pipe:1"))
                a=array.array("h");a.frombytes(raw)
                def rms(t):
                    part=a[int(t*8000):int((t+.20)*8000)]
                    return math.sqrt(sum(x*x for x in part)/len(part))
                self.assertLess(rms(.8),80)
                self.assertGreater(rms(1.8),300)
    def test_real_mkv_separate_tracks_and_offset(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"obs.mkv"
            # Three synthetic pulses, no copied sounds. Mic has 2 s delayed start.
            expr="0.35*sin(2*PI*440*t)*(between(t,5,5.35)+between(t,5.55,5.90)+between(t,6.1,6.45))"
            core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=14","-f","lavfi","-i","anullsrc=r=8000:cl=mono","-itsoffset","2","-f","lavfi","-i",f"aevalsrc='{expr}':s=8000:d=12","-t","14","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",src),None)
            m=core.probe(src);self.assertEqual(len(m.audio),2)
            levels=core.mic_envelope(m,1);self.assertGreaterEqual(len(levels),110)
            coarse=core.audio_levels(m,1);self.assertTrue(7<=max(range(len(coarse)),key=lambda i:coarse[i])<=8)
            hits=episodes.acoustic(levels,m.duration)
            self.assertTrue(any(6.7<=x["time"]<=8.6 for x in hits),hits)
            self.assertFalse(episodes.acoustic(core.mic_envelope(m,0),m.duration))
            c=core.analyze(m,0,1,5,5,min_score=5,detect_episodes=True)
            self.assertTrue(any(x.score_details["acoustic_points"]>0 for x in c))
            stop=threading.Event();stop.set()
            with self.assertRaises(core.Cancelled):core.mic_envelope(m,1,stop)
