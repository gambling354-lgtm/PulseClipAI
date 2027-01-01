"""Synthetic event timelines; no actual gameplay or model accuracy claims."""
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, highlight_plan as h, playerkills, storage, studio_worker
from pulseclip.cache import fingerprint

def kill(t,count=1):return playerkills.Kill(t,count,"K/D/A",1)
def clips(*ts,duration=600):return playerkills.build_clips([kill(t) for t in ts],duration)
def fight(a,b,strength=.82,contrast=.3):
    return {"start":a,"end":b,"strength":strength,"contrast":contrast,"active_seconds":(b-a)*.8}
def voice(a,b,role="Микрофон",score=90):
    return core.Clip(max(0,a-10),b+12,score,[role,"Реплика"],anchor=(a+b)/2,
                     score_details={"voice_reaction":True,"voice_start":a,"voice_end":b,"voice_role":role,"voice_evidence":"acoustic"})
def combat(a,b):
    return core.Clip(max(0,a-12),b+18,75,[],anchor=(a+b)/2,signals=[.8,0,.8],
                     score_details={"combat_points":10,"combat_focus_coverage":1,"combat_contrast":.3,"combat_start":a,"combat_end":b})
def times(rows):
    return sorted(t for c in rows for t in c.score_details.get("times",[]))

class PlanTests(unittest.TestCase):
    def test_long_fight_expands_after_last_kill(self):
        old=clips(100)
        out=h.refine_kills(old,[fight(68,144)],600)
        self.assertEqual(len(out),1);self.assertEqual(times(out),[100])
        self.assertLessEqual(out[0].start,62);self.assertGreaterEqual(out[0].end,152)
        self.assertEqual(old[0].end,118)
        self.assertTrue(out[0].score_details["has_combat_candidate"])
    def test_two_groups_merge_using_single_observed_fight(self):
        old=clips(100,132)
        self.assertEqual(len(old),2)
        out=h.refine_kills(old,[fight(91,143)],600)
        self.assertEqual(len(out),1);self.assertEqual(times(out),[100,132])
        self.assertEqual(out[0].score_details["player_kills"],2)
        self.assertEqual(out[0].score_details["event_counts"],[1,1])
    def test_padded_overlap_is_not_same_fight(self):
        old=clips(100,135)
        out=h.refine_kills(old,[fight(95,105),fight(128,140)],600)
        self.assertEqual(len(out),2);self.assertEqual(times(out),[100,135])
    def test_very_long_activity_does_not_create_giant_video(self):
        old=clips(100,160,230,300)
        out=h.refine_kills(old,[fight(30,380)],600)
        self.assertEqual(times(out),[100,160,230,300])
        self.assertEqual(len(out),4)
        self.assertTrue(all(c.end-c.start<=120+1e-6 for c in out))
    def test_steady_noise_and_motion_does_not_extend(self):
        old=clips(100)
        out=h.refine_kills(old,[fight(25,190,contrast=.01)],600)
        self.assertEqual(out,old)
    def test_source_bounds_and_user_context(self):
        out=h.refine_kills(clips(2,197,duration=200),[fight(0,30),fight(160,200)],200)
        self.assertEqual(times(out),[2,197])
        self.assertEqual(out[0].start,0);self.assertEqual(out[-1].end,200)
    def test_voice_during_fight_keeps_aftermath(self):
        out=h.refine_kills(clips(100),[fight(90,134)],600)
        result=h.voice(out,[voice(138,146)],600)
        self.assertEqual(len(result),1)
        self.assertGreaterEqual(result[0].end,150)
        self.assertTrue(result[0].score_details["has_voice_reaction"])
    def test_independent_laughter_inside_long_padding_kept(self):
        out=h.voice(clips(100),[voice(80,83)],600)
        self.assertEqual(len(out),2);self.assertEqual(times(out),[100])
        self.assertTrue(any(c.score_details.get("voice_reaction") for c in out))
    def test_cross_track_reaction_dedup_without_losing_other_phrase(self):
        out=h.voice([], [voice(10,13),voice(10.3,13.2,"Команда",88),voice(17,19)],600)
        self.assertEqual(len(out),2)
        self.assertEqual(set(out[0].score_details.get("voice_sources",[])),{"Микрофон","Команда"})
    def test_duplicate_game_sound_in_mic_dropped_but_speech_preserved(self):
        c=voice(10,12);other=voice(10,12,"Команда")
        trace={"duplicate_audio":[.99]*20,"mic_residual_db":[-60]*20}
        self.assertEqual(h.filter_mic_copies([c,other],trace,20),([other],1))
        c.score_details["voice_evidences"]=["acoustic","phrase"]
        self.assertEqual(h.filter_mic_copies([c],trace,20),([c],0))
    def test_copy_with_independent_residual_not_removed(self):
        c=voice(10,12)
        trace={"duplicate_audio":[.99]*20,"mic_residual_db":[-20]*20}
        self.assertEqual(h.filter_mic_copies([c],trace,20),([c],0))
    def test_budget_zero_still_preserves_kill(self):
        out=h.voice(clips(100),[voice(200,204)],600,0)
        self.assertEqual(times(out),[100]);self.assertEqual(len(out),1)
    def test_voice_beyond_cap_stays_independent(self):
        old=clips(100)
        old[0].end=197
        old[0].score_details["combat_evidence_spans"]=[[100,197]]
        out=h.voice(old,[voice(196,207)],600)
        self.assertEqual(len(out),2);self.assertEqual(old[0].end,197)
    def test_ignores_invalid_evidence(self):
        old=clips(100)
        self.assertEqual(h.refine_kills(old,[{},fight(200,0),fight(float("nan"),200)],600),old)
    def test_raw_episode_recovered_when_global_ranker_misses_it(self):
        raw={**fight(180,225),"time":201,"focus_start":185,"focus_end":219}
        pool=h.episode_candidates([raw],600)
        self.assertEqual(len(pool),1)
        self.assertEqual((pool[0].start,pool[0].end),(168,243))
        out=h.supplements(clips(100),pool,600)
        self.assertEqual(len(out),2)
        self.assertTrue(out[1].score_details["raw_episode_candidate"])
    def test_fight_with_existing_kill_not_duplicated_even_if_longer(self):
        old=clips(100)
        self.assertEqual(h.supplements(old,[combat(70,150)],600),old)
    def test_candidate_inside_kill_not_duplicated(self):
        old=clips(100)
        self.assertEqual(h.supplements(old,[combat(95,110)],600),old)
    def test_separate_candidate_overlap_padding_trimmed(self):
        old=clips(100)
        result=h.supplements(old,[combat(123,135)],600)
        self.assertEqual(len(result),2)
        self.assertEqual(result[1].start,118)
        self.assertGreaterEqual(result[1].end,135)
    def test_loud_only_or_flat_background_rejected(self):
        old=clips(100)
        c=core.Clip(200,220,99,[],anchor=210,signals=[1,0,1],score_details={"persistence":.9,"local_contrast":0})
        self.assertEqual(h.supplements(old,[c],600),old)
    def test_flat_combat_candidate_rejected(self):
        c=combat(100,160);c.score_details["combat_contrast"]=.01
        self.assertEqual(h.supplements([], [c],600),[])
    def test_duplicate_automatic_spans_count_once(self):
        result=h.supplements([], [combat(100,130),combat(104,131),combat(150,160)],600)
        self.assertEqual(len(result),2)

class WorkerTests(unittest.TestCase):
    def job(self,mode,stats,events,episode_rows=(),voices=()):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"recording.mkv";p.write_bytes(b"synthetic identity")
            m=core.Media(str(p),600,1920,1080,[])
            def analyze(*args,**kw):
                kw["trace"]({"episodes":list(episode_rows)})
                return [] # Simulate the globally ranked list missing a combat candidate
            with patch.object(playerkills,"preflight",return_value={"ok":True,"gpu":False,"note":"ok"}),\
                 patch.object(playerkills,"scan",return_value=(events,stats)),\
                 patch("pulseclip.voice_reactions.analyze",return_value=list(voices)),\
                 patch.object(core,"analyze",side_effect=analyze):
                return studio_worker.execute({"kind":"analyze","mode":mode,"media":asdict(m),"identity":fingerprint(p),"roi":[.04,.05,.08,.02],"cache":False,"prefs":{"personalize":False}},None,lambda *x:None,lambda x:None)
    def test_worker_actual_trace_not_only_ranked_results(self):
        result=self.job("hybrid",{"frames":600,"readable":550,"resets":0},[kill(100)], [fight(65,145)], [voice(147,154)])
        self.assertEqual(len(result["clips"]),1)
        c=result["clips"][0];self.assertEqual(c["score_details"]["player_kills"],1)
        self.assertGreaterEqual(c["end"],159);self.assertLessEqual(c["start"],59)
    def test_lobby_coverage_does_not_erase_local_kills(self):
        result=self.job("ocr",{"frames":600,"readable":120,"resets":0,"initial_kda":[0,0,0]},[kill(100)])
        c=result["clips"][0]
        self.assertEqual(c["score_details"]["player_kills"],1)
        self.assertTrue(c["score_details"]["partial_kda_coverage"])
        self.assertIn("20%",result["note"])
    def test_unreliable_counter_still_rejected(self):
        result=self.job("ocr",{"frames":600,"readable":6,"resets":0,"initial_kda":[0,0,0]},[kill(100)])
        self.assertEqual(result["clips"],[])
if __name__=="__main__":unittest.main()
