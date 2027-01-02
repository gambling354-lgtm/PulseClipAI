"""Regression cases for menu-heavy captures, reactions and auto caption generation."""
import unittest
from unittest.mock import patch
import numpy as np
from pulseclip import playerkills as p, core, voice_reactions as v, studio_worker as worker

class MenuAndVoiceTests(unittest.TestCase):
    def test_scaled_hud_after_menu_even_with_playhead_in_menu(self):
        media=core.Media("synthetic.mkv",1000,1920,1080,[])
        target=tuple(x*1.35 for x in (.037,.054,.052,.023))
        def read(media,roi,at,stop=None,**kw):
            return (int(at//100),1,2) if roi==target and at>=700 else None
        with patch.object(p,"read_roi_at",side_effect=read),patch.object(p,"_discover_region") as fallback:
            self.assertEqual(p.discover(media,at=10),target)
            fallback.assert_not_called()
            self.assertTrue(p.preflight(media,target,at=10)["ok"])
            self.assertTrue(p.validate_profile(media,target))
    def test_tracker_ignores_menu_and_preserves_verified_event(self):
        t=p.KdaTracker()
        for i in range(90):t.observe(i,None)
        for i in range(90,95):t.observe(i,(0,0,0))
        for i in range(95,99):t.observe(i,(1,0,0))
        for i in range(99,150):t.observe(i,None)
        self.assertEqual((t.first_read,t.last_read),(90,98))
        self.assertEqual([(e.time,e.count) for e in t.events],[(95,1)])
    def test_high_pitch_without_volume_spike(self):
        rows=np.tile([-28.,.65,120.,.3],(200,1))
        rows[100:112,2]=330
        hits=v.detect(rows,20)
        self.assertTrue(any("возглас" in h["label"] for h in hits))
        self.assertEqual(v.detect(np.tile([-28.,.65,120.,.3],(200,1)),20),[])
    def test_laughter_like_pulses(self):
        rows=np.tile([-36.,.65,120.,.3],(200,1))
        for i in range(80,100,4):rows[i:i+2]=[-15.,.65,190.,.3]
        hits=v.detect(rows,20)
        self.assertTrue(any("Смехоподобный" in h["label"] for h in hits))
    def test_reaction_without_kill(self):
        c=core.Clip(8,18,80,["Микрофон","Смехоподобный ритм"],score_details={"voice_start":10,"voice_end":11})
        self.assertEqual(v.merge([], [c]), [c])
    def test_caption_source_timestamps(self):
        m=core.Media("sample.mkv",100,1920,1080,[{}])
        c=core.Clip(20,25,90,[])
        with patch.object(core,"run"),patch.object(core,"speech_segments",return_value=[{"start":1,"end":2,"text":" тест","words":[{"start":1,"end":2,"word":" тест"}]}]):
            rows=worker.generate_captions(m,c,0,"small","cuda",None,lambda *x:None,lambda *x:None)
        self.assertEqual((rows[0]["start"],rows[0]["end"]),(21,22))
        self.assertEqual(rows[0]["words"][0]["start"],21)

if __name__=="__main__":unittest.main()
