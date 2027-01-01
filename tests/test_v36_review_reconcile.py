"""Regression cases for persisted reviews and long-recording selection."""
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, highlight_plan as h, playerkills, reconcile, storage, studio_worker, studio_pro, preference_model
from pulseclip.cache import fingerprint

def kill(*ts):
    return playerkills.build_clips([playerkills.Kill(t,1,"K/D/A",1) for t in ts],3900)
def voice(t,score=90):
    return core.Clip(t-10,t+14,score,["Голос"],anchor=t+1,score_details={"voice_reaction":True,"voice_start":t,"voice_end":t+2,"voice_role":"Микрофон"})
def current(rows):return [c for c in rows if not c.score_details.get("preserved_edit")]

class Reviews(unittest.TestCase):
    def test_rating_tracks_event_not_padding(self):
        old=voice(100);old.rating=-1;old.favorite=True;old.start=88
        new=voice(100.5,83)
        rows,stats=reconcile.restore([new],[old],3900)
        self.assertEqual(stats,{"restored":1,"preserved":0})
        self.assertEqual((rows[0].rating,rows[0].favorite,rows[0].score,rows[0].start),(-1,True,83,new.start))
        self.assertEqual(new.rating,0)
    def test_adjacent_phrases_do_not_inherit_rating(self):
        old=voice(100);old.rating=-1
        rows,stats=reconcile.restore([voice(104)],[old],3900)
        self.assertEqual(stats["restored"],0)
        self.assertEqual(current(rows)[0].rating,0)
    def test_kill_timestamp_shift(self):
        old=kill(100)[0];old.rating=1
        rows,stats=reconcile.restore(kill(101.3),[old],3900)
        self.assertEqual(stats["restored"],1)
        self.assertEqual(rows[0].score_details["times"],[101.3])
        self.assertEqual(rows[0].rating,1)
    def test_group_change_does_not_transfer_rejection(self):
        old=kill(100)[0];old.rating=-1
        rows,stats=reconcile.restore(kill(100,109),[old],3900)
        self.assertEqual(stats["preserved"],1)
        self.assertEqual(current(rows)[0].rating,0)
        self.assertEqual(sum(c.score_details["player_kills"] for c in current(rows)),2)
    def test_ambiguous_match(self):
        old=kill(100)[0];old.rating=-1
        rows,stats=reconcile.restore(kill(99)+kill(101),[old],3900)
        self.assertEqual(stats["restored"],0)
        self.assertEqual(len(current(rows)),2)
    def test_two_old_reviews_are_ambiguous(self):
        a,b=voice(99.9),voice(100.1);a.rating=1;b.rating=-1
        rows,stats=reconcile.restore([voice(100)],[a,b],3900)
        self.assertEqual(stats,{"preserved":2,"restored":0})
    def test_keep_bounds_title_framing_caption(self):
        old=kill(100)[0];old.start=93;old.end=111;old.bounds_edited=True
        old.title="Мой клип";old.title_edited=True;old.captions_edited=True;old.framing_edited=True
        old.framing={"position":.4};old.segments=[{"start":98,"end":99,"text":"Привет"}];old.transcript="Привет"
        rows,stats=reconcile.restore(kill(101),[old],3900)
        self.assertEqual(stats["restored"],1)
        c=rows[0]
        self.assertEqual((c.start,c.end,c.title,c.framing,c.segments,c.transcript),(93,111,old.title,old.framing,old.segments,old.transcript))
        self.assertEqual(c.score_details["times"],[101])
    def test_manual_cut_excluding_new_event(self):
        old=kill(100)[0];old.start=95;old.end=100.1;old.bounds_edited=True
        rows,stats=reconcile.restore(kill(101),[old],3900)
        self.assertEqual(stats["preserved"],1)
        self.assertEqual(len(current(rows)),1)
    def test_attached_reaction_outside_old_bounds(self):
        old=kill(100)[0];old.start=95;old.end=105;old.bounds_edited=True
        new=kill(100)[0];new.score_details["voice_events"]=[{"start":110,"end":113}]
        rows,stats=reconcile.restore([new],[old],3900)
        self.assertEqual(stats["preserved"],1)
    def test_manual_unanchored_preserved(self):
        old=core.Clip(90,114,50,[],manual=True)
        rows,stats=reconcile.restore([voice(100)],[old],3900)
        self.assertEqual(stats["preserved"],1)
    def test_outside_source_not_restored(self):
        old=voice(3800);old.rating=1
        self.assertEqual(reconcile.restore([voice(100)],[old],600)[1],{"restored":0,"preserved":0})
    def test_idempotent_unmatched(self):
        old=voice(100);old.rating=-1
        a,_=reconcile.restore([voice(200)],[old],3900)
        b,_=reconcile.restore([voice(200)],a,3900)
        self.assertEqual(a,b)
    def test_rating_only_remains_training_evidence(self):
        old=voice(100);old.rating=1
        edited=voice(150);edited.rating=-1;edited.bounds_edited=True
        rows,_=reconcile.restore([voice(250)],[old,edited],3900)
        history=[("file",rows)]
        self.assertEqual(studio_pro.profile(history),{"voice_mic":(1,0)})
        self.assertEqual(len(preference_model.training_rows(history)),1)
    def test_worker_stores_restored_rating(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"rec.mkv";p.write_bytes(b"synthetic identity")
            m=core.Media(str(p),3900,1920,1080,[])
            old=kill(100)[0];old.rating=-1;storage.remember(str(p),[old])
            with patch.object(playerkills,"preflight",return_value={"ok":True,"gpu":False,"note":"ok"}),patch.object(playerkills,"scan",return_value=([playerkills.Kill(101,1,"K/D/A",1)],{"frames":600,"readable":550,"resets":0})):
                result=studio_worker.execute({"kind":"analyze","mode":"ocr","media":asdict(m),"identity":fingerprint(p),"roi":[.04,.05,.08,.02],"cache":False,"prefs":{"personalize":False}},None,lambda *x:None,lambda x:None)
            self.assertEqual(result["review_stats"]["restored"],1)
            self.assertEqual(storage.stored(str(p))[0].rating,-1)

class Diversity(unittest.TestCase):
    def test_long_match_reserves_slots(self):
        rows=[voice(20+i*8,99-i%3) for i in range(20)]+[voice(t,88) for t in (800,1500,2200,3200)]
        out=h.diverse_budget(rows,3900,10)
        self.assertEqual(len(out),10)
        self.assertEqual(sum(c.anchor>600 for c in out),3)
    def test_weak_distant_candidate_not_promoted(self):
        rows=[voice(20+i*10,95) for i in range(12)]+[voice(3000,54)]
        self.assertNotIn(rows[-1],h.diverse_budget(rows,3900,10))
    def test_small_budget_or_short_recording(self):
        rows=[voice(100,99),voice(200,98),voice(400,89),voice(700,80)]
        self.assertEqual(h.diverse_budget(rows,1000,3),rows[:3])
        self.assertEqual(h.diverse_budget(rows,500,3),rows[:3])
    def test_selection_does_not_limit_kills(self):
        exact=kill(400,800,1200,1600,2000,2400,2800)
        out=h.voice(exact,[voice(20+i*8,99) for i in range(20)]+[voice(3300,88)],3900,8)
        self.assertEqual(sum(c.score_details.get("player_kills",0) for c in out),7)
        self.assertTrue(any(c.anchor>3200 for c in out))
    def test_combat_candidates_across_match(self):
        def combat(t,score):
            return core.Clip(t-10,t+20,score,[],anchor=t,signals=[.8,0,.8],score_details={"combat_points":10,"combat_focus_coverage":1,"combat_contrast":.3,"combat_start":t-2,"combat_end":t+5})
        pool=[combat(20+i*15,95) for i in range(12)]+[combat(3300,86)]
        out=h.supplements(kill(2000),pool,3900,8)
        self.assertEqual(len(out),9)
        self.assertTrue(any(c.anchor>3200 for c in out))
    def test_duplicate_reactions_do_not_consume_slots(self):
        out=h.voice([], [voice(100),voice(100.1),voice(200),voice(300)],3900,3)
        self.assertEqual(len(out),3)

if __name__=="__main__":unittest.main()
