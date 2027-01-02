import unittest
from unittest.mock import patch
from pulseclip import voice_reactions as v,core,highlight_plan as h,studio_prefs

def hit(t,kind,score=.7,start=None,end=None):
    return dict(time=t,start=t-.3 if start is None else start,end=t+.4 if end is None else end,label=kind,evidence=kind,strength=score)
def voice(t):
    return core.Clip(t-8,t+10,80,[],anchor=t,score_details={"voice_reaction":True,"voice_start":t,"voice_end":t+1,"voice_role":"Микрофон"})

class Tests(unittest.TestCase):
    def test_matched_phrase_and_acoustic_rank_above_loud_alone(self):
        fused=v.fuse_hits([hit(10,"acoustic",.8),hit(10.2,"phrase",.78),hit(40,"acoustic",.83)])
        self.assertGreater(fused[0]["strength"],fused[1]["strength"])
        self.assertEqual(fused[0]["corroboration"],.07)
    def test_repeated_same_signal_not_bonus(self):
        self.assertEqual(v.fuse_hits([hit(10,"acoustic"),hit(10.2,"acoustic")])[0]["corroboration"],0)
    def test_unrelated_nearby_phrase_not_bonus(self):
        self.assertEqual(v.fuse_hits([hit(10,"acoustic"),hit(12.8,"phrase")])[0]["corroboration"],0)
    def test_ast_cannot_inflate_beyond_one(self):
        r=v.fuse_hits([hit(10,"acoustic",.99),hit(10,"phrase",.95),hit(10,"ast",.95,5,15)])[0]
        self.assertEqual(r["strength"],1)
        self.assertEqual(r["corroboration"],.11)
    def test_cross_track_setup_retained_and_no_earlier_irrelevant_setup(self):
        c=voice(40)
        rows={"Другая дорожка":[dict(start=20,end=25,text="Смотри"),dict(start=29,end=37,text="Сейчас покажу")]}
        v.cross_track_context([c],rows,100)
        self.assertEqual(c.start,28.5)
        self.assertEqual(c.score_details["dialogue_setup"],[29,37])
        self.assertEqual(c.score,80)
    def test_cross_track_same_role_and_distant_not_used(self):
        c=voice(40)
        v.cross_track_context([c],{"Микрофон":[dict(start=29,end=37,text="смотри")],"Другая":[dict(start=20,end=25,text="смотри")]},100)
        self.assertNotIn("dialogue_setup",c.score_details)
    def test_padding_trim_does_not_remove_setup(self):
        c=voice(40);v.cross_track_context([c],{"Другая дорожка":[dict(start=29,end=37,text="Смотри")]},100)
        other=core.Clip(10,38,95,[],anchor=20)
        result=h.voice([other],[c],100)
        self.assertLessEqual(result[-1].start,29)
    def test_worker_actual_transcript_two_tracks(self):
        class Media:duration=100
        def trans(media,track,*args):
            return [{"start":29,"end":37,"text":"Смотри, сейчас покажу"}] if track==0 else []
        with patch.object(v,"scan",side_effect=[ [hit(40,"acoustic")], [] ]),patch.object(core,"speech_segments",side_effect=trans):
            # mic=1 processed first; game=0 contains setup.
            result=v.analyze(Media(),0,1,None,lambda *a:None,lambda x:None,None,studio_prefs.DEFAULTS,speech=True)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].score_details["dialogue_setup"],[29,37])
        self.assertLessEqual(result[0].start,29)

if __name__=="__main__":unittest.main()
