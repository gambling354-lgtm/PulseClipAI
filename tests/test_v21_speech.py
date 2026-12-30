import unittest
from unittest.mock import patch
from pulseclip import core,reactions

class SpeechConfidence(unittest.TestCase):
    def test_silence_low_confidence_does_not_rank_but_text_retained(self):
        rows=[{"start":2,"end":4,"text":"офигеть","avg_logprob":-1.3,"no_speech_prob":.95}]
        seg=reactions.sanitize_segments(rows,20)
        self.assertEqual(seg[0]["text"],"офигеть")
        self.assertEqual(reactions.candidates(seg,[0.]*20,20),[])
        seg[0]["no_speech_prob"]=.1
        self.assertEqual(len(reactions.candidates(seg,[0.]*20,20)),1)
    def test_low_probability_words_no_fallback(self):
        rows=[{"start":1,"end":3,"text":"ничего себе","words":[{"start":1,"end":1.5,"word":"ничего","probability":.1},{"start":2,"end":2.5,"word":" себе","probability":.8}]}]
        out=reactions.sanitize_segments(rows,10)
        self.assertEqual(reactions.candidates(out,[0.]*10,10),[])
        out[0]["words"][0]["probability"]=.9
        self.assertEqual(len(reactions.candidates(out,[0.]*10,10)),1)
    def test_short_setup_only_when_adjacent(self):
        rows=[{"start":2,"end":3,"text":"смотри"},{"start":8,"end":9,"text":"смотри внимательно"},{"start":11,"end":12,"text":"ха-ха"}]
        hits=reactions.candidates(rows,[0.]*20,20)
        self.assertEqual(len(hits),1);self.assertEqual(hits[0]["setup_start"],8)
        self.assertNotIn("setup_start",reactions.candidates([rows[0],rows[2]],[0.]*20,20)[0])
    def test_bounds_and_bonus(self):
        rows=[{"start":12,"end":15,"text":"Смотри, сейчас покажу"},{"start":18,"end":19,"text":"ха-ха","words":[{"start":18,"end":19,"word":"ха-ха","probability":.9}]}]
        m=core.Media("unused",40,320,180,[{}])
        for length,expected in [(15,True),(4,False)]:
            with patch.object(core,"audio_levels",return_value=[-70.]*40),patch.object(core,"motion_levels",return_value=[0.]*40),patch.object(core,"speech_segments",return_value=rows):
                c=core.analyze(m,None,0,count=1,length=length,max_clip=length,use_speech=True,smart_context=True)[0]
            self.assertEqual(c.score_details["speech_setup_in_clip"],expected)
            self.assertEqual(c.score_details["speech_setup_points"]>0,expected)
            self.assertLessEqual(c.end-c.start,length+.001)
            if expected:self.assertLessEqual(c.start,12)
