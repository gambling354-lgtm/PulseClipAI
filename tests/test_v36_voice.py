"""Synthetic regressions; no real user recordings or pretrained model required."""
import unittest
from unittest.mock import patch
import numpy as np
from pulseclip import voice_reactions as vr, studio_prefs, core

def rows(n=600):
    a=np.zeros((n,4),dtype=float)
    a[:,0]=-65
    return a

def hit(t,evidence="acoustic",strength=.7,start=None,end=None):
    return dict(time=t,start=t-.3 if start is None else start,end=t+.4 if end is None else end,label=evidence,evidence=evidence,strength=strength)

class VoiceTests(unittest.TestCase):
    def test_rough_pulses_only_mic(self):
        z=rows()
        for i in [100,104,108,112]:
            z[i:i+2]=[-17,.23,180,.7]
        h=vr.detect(z,60)
        self.assertEqual(len(h),1,h)
        self.assertIn("Шумноподобная",h[0]["label"])
        self.assertLessEqual(h[0]["strength"],.7)
        self.assertEqual(vr.detect(z,60,mixed=True),[])
        self.assertEqual(vr.detect(z,60,sensitivity="strict"),[])
    def test_steady_noise_and_impulse(self):
        z=rows();z[90:180]=[-18,.18,175,.8];z[300:302]=[-8,.22,195,.8]
        self.assertEqual(vr.detect(z,60),[])
    def test_sensitivity_and_validation(self):
        self.assertEqual(studio_prefs.validate({"reaction_sensitivity":"sensitive"})["reaction_sensitivity"],"sensitive")
        self.assertEqual(studio_prefs.validate({"reaction_sensitivity":"invalid"})["reaction_sensitivity"],"balanced")
        z=rows();z[5:50]=[-30,.8,170,.4]
        z[100:112]=[-28,.8,220,.4];z[106:112,2]=260
        self.assertEqual(vr.detect(z,60,sensitivity="strict"),[])
        self.assertTrue(vr.detect(z,60,sensitivity="sensitive"))
    def test_context_retains_conversation(self):
        z=rows();z[10:75]=[-34,.7,150,.4];z[78:102]=[-34,.7,150,.4]
        z[105:117]=[-14,.8,230,.5];z[120:205]=[-34,.7,180,.4]
        h=vr.detect(z,60)[0]
        a,b=vr.clip_bounds(h,60)
        self.assertLess(a,2);self.assertGreater(b,21)
        self.assertGreater(b-a,20)
    def test_corroboration_uses_narrow_event_and_nontransitive_groups(self):
        h=vr.fuse_hits([hit(10),hit(11,"ast",.65,6,16),hit(12,"phrase"),hit(14.5)])
        self.assertEqual(len(h),2)
        self.assertEqual(h[0]["evidences"],["acoustic","ast","phrase"])
        self.assertGreater(h[0]["start"],9)
        self.assertLess(h[0]["end"],13)
        self.assertEqual(h[0]["evidence"],"ast")
    def test_distinct_anchors_not_merged_by_context(self):
        self.assertEqual(len(vr.fuse_hits([hit(10,"ast",.6,5,15),hit(16,"ast",.8,11,21)])),2)
    def test_recording_bounds(self):
        self.assertEqual(vr.clip_bounds(hit(.3),10)[0],0)
        self.assertEqual(vr.clip_bounds(hit(9.3),10)[1],10)
    def test_no_audio_tracks(self):
        messages=[]
        self.assertEqual(vr.analyze(None,None,None,None,lambda *a:None,messages.append,None,{}),[])
        self.assertTrue(messages)
    def test_fusion_in_analyzer(self):
        class Media:duration=60
        with patch.object(vr,"scan",return_value=[hit(10),hit(11,"ast"),hit(35)]):
            out=vr.analyze(Media(),None,0,None,lambda *a:None,lambda x:None,None,studio_prefs.DEFAULTS)
        self.assertEqual(len(out),2)
        self.assertEqual(out[0].score_details["voice_evidences"],["acoustic","ast"])
    def test_cross_track_dedup_without_changing_kill(self):
        kill=core.Clip(0,20,99,["KDA"],score_details={"player_kills":1})
        def c(a,b,t,role,score):
            return core.Clip(a,b,score,[role,"Реплика"],anchor=t,score_details={"voice_reaction":True,"voice_role":role,"voice_start":t-.5,"voice_end":t+.5})
        out=vr.merge([kill],[c(5,25,10,"mic",90),c(21,40,31,"mic",80),c(25,46,32,"game",79)],12)
        self.assertEqual(len(out),2)
        self.assertEqual((kill.start,kill.end),(0,20))
        self.assertTrue(kill.score_details["has_voice_reaction"])
        self.assertIn("game",out[1].score_details["voice_sources"])
    def test_bad_speech_does_not_discard_acoustic_result(self):
        class Media:duration=60
        with patch.object(vr,"scan",return_value=[hit(10)]),patch.object(core,"speech_segments",return_value={"bad":"data"}):
            out=vr.analyze(Media(),None,0,None,lambda *a:None,lambda x:None,None,studio_prefs.DEFAULTS,speech=True)
        self.assertEqual(len(out),1)
    def test_waveform_cache_reuses_features_for_other_sensitivity(self):
        class Media:duration=20.;path="synthetic"
        class Cache:
            def __init__(self):self.d={}
            def get(self,k):return self.d.get(tuple(k))
            def put(self,k,v):self.d[tuple(k)]=v
        rng=np.random.default_rng(42);t=np.arange(20*vr.RATE)/vr.RATE
        x=rng.normal(0,.001,len(t))
        for a in [7,7.4,7.8,8.2,8.6]:
            m=(t>=a)&(t<a+.2)
            x[m]+=.21*rng.normal(0,1,m.sum())+.12*np.sin(2*np.pi*310*t[m])
        raw=(x*32768).clip(-32768,32767).astype("<i2").tobytes()
        cache=Cache()
        with patch.object(core,"pipe_blocks",return_value=[raw]) as decode,patch.object(core,"ffmpeg",return_value=[]):
            first=vr.scan(Media(),0,None,lambda p:None,cache)
            self.assertEqual(len(first),1)
            second=vr.scan(Media(),0,None,lambda p:None,cache,sensitivity="sensitive")
            self.assertEqual(decode.call_count,1)
            self.assertEqual(first,second)
            strict=vr.scan(Media(),0,None,lambda p:None,cache,sensitivity="strict")
            self.assertEqual(strict,[])
            self.assertEqual(decode.call_count,1)
    def test_independent_reaction_budget(self):
        self.assertEqual(studio_prefs.validate({"reaction_limit":40,"extra_limit":0})["reaction_limit"],40)
        self.assertEqual(studio_prefs.validate({"reaction_limit":999})["reaction_limit"],20)
        kill=core.Clip(0,20,99,["KDA"],score_details={"player_kills":1})
        candidates=[core.Clip(t-5,t+5,80,["mic","reaction"],anchor=t,score_details={"voice_reaction":True,"voice_start":t-.5,"voice_end":t+.5}) for t in range(40,400,20)]
        result=vr.merge([kill],candidates,10)
        self.assertEqual(len(result),11)
        self.assertIs(result[0],kill)
    def test_long_features(self):
        z=rows(36000)
        for t in range(120,35000,1200):
            z[t:t+9]=[-12,.7,210,.5];z[t+4:t+9,2]=255
        h=vr.detect(z,3600)
        self.assertGreater(len(h),20)
        self.assertTrue(all(0<=x["start"]<x["end"]<=3600 for x in h))
if __name__=="__main__":unittest.main()
