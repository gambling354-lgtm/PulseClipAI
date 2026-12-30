import json, math, os, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, episodes, killfeed, selection, storage

class KillFeedDetectorTests(unittest.TestCase):
    def test_detects_new_hud_activity_and_merges_disappear_transition(self):
        levels=[0.0]*40
        levels[8]=7.0;levels[9]=5.0;levels[12]=6.5;levels[13]=5.5
        levels[28]=8.0
        hits=killfeed.detect(levels,40)
        self.assertEqual(len(hits),2,hits)
        self.assertEqual(hits[0]["time"],8)
        self.assertEqual(hits[1]["time"],28)
        self.assertIn("возможное событие",hits[0]["label"])
    def test_constant_overlay_is_not_an_event(self):
        self.assertEqual(killfeed.detect([0.0]*100,100),[])
        self.assertEqual(killfeed.detect([3.0]*100,100),[])
    def test_nan_and_infinity_are_ignored(self):
        rows=[0.0]*12+[float("nan"),float("inf"),8.0,0.0,0.0]
        hits=killfeed.detect(rows,len(rows))
        self.assertTrue(hits)
        self.assertTrue(all(math.isfinite(x["time"]) for x in hits))

class LongerClipTests(unittest.TestCase):
    def test_adaptive_clip_no_longer_defaults_to_sixty_five_percent(self):
        rows=[(0.,i,0,0,0) for i in range(120)]
        a,b=selection.context_bounds(50,30,120,rows,True,0)
        self.assertGreaterEqual(b-a,27.0-0.01)
        self.assertLessEqual(b-a,48.0+0.01)
    def test_full_combat_span_plus_context_is_preserved(self):
        hit={"start":30.,"end":76.,"focus_start":51.,"focus_end":67.}
        a,b=episodes.context_bounds(hit,120,before=8,after=12,max_clip=0)
        self.assertEqual((a,b),(22.,88.))
    def test_explicit_maximum_keeps_focus_inside(self):
        hit={"start":10.,"end":90.,"focus_start":50.,"focus_end":65.}
        a,b=episodes.context_bounds(hit,100,before=8,after=12,max_clip=40)
        self.assertLessEqual(b-a,40.01)
        self.assertLessEqual(a,50.)
        self.assertGreaterEqual(b,65.)
    def test_short_recording_clamps_without_invalid_bounds(self):
        hit={"start":0.,"end":4.,"focus_start":1.,"focus_end":3.}
        a,b=episodes.context_bounds(hit,4,before=8,after=12)
        self.assertEqual((a,b),(0.,4.))

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class KillFeedMediaIntegration(unittest.TestCase):
    def test_real_video_top_right_hud_change_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"hud.mkv"
            graph="drawbox=x=iw*0.72:y=ih*0.04:w=iw*0.24:h=ih*0.20:color=white:t=fill:enable='between(t,8,11)+between(t,24,27)'"
            core.run(core.ffmpeg("-f","lavfi","-i","color=c=black:s=640x360:r=10:d=36","-vf",graph,"-an","-c:v","libx264","-preset","ultrafast",src),timeout=90)
            media=core.probe(src)
            levels=core.killfeed_levels(media)
            hits=killfeed.detect(levels,media.duration)
            self.assertTrue(any(7<=h["time"]<=12 for h in hits),hits)
            self.assertTrue(any(23<=h["time"]<=28 for h in hits),hits)

    def test_analyze_adds_killfeed_candidates_to_results(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"hud.mkv"
            graph="drawbox=x=iw*0.72:y=ih*0.04:w=iw*0.24:h=ih*0.20:color=white:t=fill:enable='between(t,8,11)+between(t,24,27)'"
            core.run(core.ffmpeg("-f","lavfi","-i","color=c=black:s=640x360:r=10:d=36","-vf",graph,"-an","-c:v","libx264","-preset","ultrafast",src),timeout=90)
            media=core.probe(src);trace={};audit=[]
            clips=core.analyze(media,None,None,count=20,length=30,min_score=0,detect_episodes=False,detect_killfeed=True,trace=trace.update,audit=audit.extend)
            self.assertTrue(trace.get("killfeed"),trace)
            self.assertTrue(any("kill feed" in r.lower() for c in clips for r in c.reasons),clips)
            self.assertTrue(any(x["details"].get("killfeed_points",0)>0 for x in audit),audit)

class SettingsMigrationTests(unittest.TestCase):
    def test_previous_factory_defaults_migrate_to_longer_clips_and_more_candidates(self):
        with tempfile.TemporaryDirectory() as d, patch.object(storage,"ROOT",Path(d)):
            Path(d,"settings.json").write_text(json.dumps({"count":8,"length":30,"min_score":"15"}),encoding="utf-8")
            cfg=storage.settings()
            self.assertEqual(cfg["count"],30)
            self.assertEqual(cfg["length"],60)
            self.assertEqual(cfg["min_score"],"0")
            self.assertTrue(cfg["killfeed_scan"])


class OpenDotaImportTests(unittest.TestCase):
    def test_fetch_parsed_match(self):
        from pulseclip import opendota
        from unittest.mock import patch
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def read(self,n):return json.dumps({"players":[{"kills_log":[{"time":10,"key":"axe"}]}]}).encode()
        with patch.object(opendota,"urlopen",return_value=Response()):
            data=opendota.fetch_match("123456789")
        self.assertEqual(data["players"][0]["kills_log"][0]["time"],10)
    def test_invalid_match_id_rejected_before_network(self):
        from pulseclip import opendota
        with self.assertRaises(ValueError):opendota.fetch_match("https://example.com")
    def test_unparsed_match_has_actionable_error(self):
        from pulseclip import opendota
        from unittest.mock import patch
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def read(self,n):return json.dumps({"players":[{"kills_log":[]}]}).encode()
        with patch.object(opendota,"urlopen",return_value=Response()):
            with self.assertRaisesRegex(ValueError,"не разобранного kills_log|нет разобранного kills_log|разобранного"):
                opendota.fetch_match("123456789")
