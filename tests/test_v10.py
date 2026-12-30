import array,itertools,random,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,selection,evaluation,features,storage,ranking

class SelectionTests(unittest.TestCase):
    def test_exact_global_selection(self):
        clips=[core.Clip(0,20,95,[]),core.Clip(0,8,65,[]),core.Clip(12,20,65,[])]
        idx,decisions=selection.choose(clips,2)
        self.assertEqual(set(idx),{1,2})
        self.assertEqual(decisions[0],"Пересекается с выбранным")
        self.assertEqual(selection.choose(clips,2,mode="legacy")[0],[0])
    def test_manual_priority_and_min_score(self):
        clips=[core.Clip(0,10,99,[]),core.Clip(2,8,5,[],category="Ручная метка"),core.Clip(11,14,2,[])]
        idx,d=selection.choose(clips,2,min_score=30)
        self.assertEqual(idx,[1])
        self.assertEqual(d[2],"Ниже минимального балла")
    def test_dp_matches_bruteforce(self):
        rng=random.Random(44)
        for _ in range(25):
            clips=[]
            for i in range(8):
                a=rng.randrange(0,20);b=a+rng.randrange(1,8)
                clips.append(core.Clip(a,b,rng.randrange(1,101),[],category="Ручная метка" if rng.random()<.2 else "Активность"))
            count=rng.randrange(1,5)
            idx,_=selection.choose(clips,count)
            def value(ids):
                return (sum(clips[i].category in selection.PRIORITY for i in ids),sum(clips[i].score for i in ids))
            possible=[ids for k in range(count+1) for ids in itertools.combinations(range(len(clips)),k) if all(clips[i].end<=clips[j].start or clips[j].end<=clips[i].start for i,j in itertools.combinations(ids,2))]
            self.assertEqual(value(idx),max(map(value,possible)))
    def test_smart_peaks_count_and_spacing(self):
        rows=[(1,i,1,1,1) for i in range(5000)]
        p=selection.smart_peaks(rows,4,100,.1)
        self.assertGreaterEqual(len(p),100)
        t=sorted(x[1] for x in p);self.assertTrue(all(b-a>=3 for a,b in zip(t,t[1:])))
    def test_multisignal_beats_spike(self):
        g=[0.]*90;m=[0.]*90;v=[0.]*90
        g[10]=1
        for i in range(50,54):g[i]=.8;v[i]=.75
        rows,details=selection.smart_evidence(g,m,v,90,"balanced")
        self.assertGreater(rows[51][0],rows[10][0])
        self.assertGreater(details[51]["agreement"],details[10]["agreement"])
        self.assertGreater(details[10]["isolated_penalty"],0)
    def test_audit_and_trace_without_leaking_transcript(self):
        m=core.Media("unused",80,320,180,[])
        activity=[0]*80;activity[10]=60;activity[40:44]=[50]*4
        audit=[]
        with patch.object(core,"motion_levels",return_value=activity):
            clips=core.analyze(m,None,None,count=1,length=5,min_score=5,audit=audit.extend)
        self.assertEqual(len(clips),1);self.assertGreater(len(audit),1)
        self.assertEqual(sum(r["decision"]=="Выбран" for r in audit),1)
        self.assertTrue(all("transcript" not in r and "segments" not in r for r in audit))
        self.assertIn("signal_points",clips[0].score_details)
    def test_context_bounds_respect_anchor_and_cap(self):
        rows=[(0.,i,0,0,0) for i in range(100)]
        for i in range(40,52):rows[i]=(1.,i,1,1,1)
        quiet=selection.context_bounds(20,30,100,rows,True,30)
        burst=selection.context_bounds(46,30,100,rows,True,30)
        self.assertLessEqual(quiet[1]-quiet[0],30)
        self.assertLessEqual(burst[1]-burst[0],30)
        self.assertTrue(burst[0]<40 and burst[1]>51)
        self.assertEqual(selection.context_bounds(20,30,100,rows,False),ranking.choose_bounds(20,30,100,rows,False))
        for t in (0,99.9):
            a,b=selection.context_bounds(t,30,100,rows,True,30)
            self.assertTrue(0<=a<=t<=b<=100)
    def test_deep_ocr_does_not_skip_unscanned_candidates(self):
        media=core.Media("unused",1000,320,180,[])
        activity=[70 if i%3==0 else 0 for i in range(1000)]
        calls=[]
        def detect(self,media,candidates,stop,progress,offsets=(-2,0,2)):
            calls.append((list(candidates),offsets));return {}
        with patch.object(core,"motion_levels",return_value=activity),patch.object(core.DotaOCR,"detect",detect):
            core.analyze(media,None,None,count=100,length=4,use_ocr=True,deep_ocr=True,ocr_step=2)
        self.assertEqual(len(calls[0][0]),80)
        self.assertTrue(any(t>500 for t in calls[1][0]),calls[1])
    def test_config_comparison_switch(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            storage.save_settings({"ranker":"typo"});self.assertEqual(storage.settings()["ranker"],"smart")
            storage.save_settings({"ranker":"legacy"});self.assertEqual(storage.settings()["ranker"],"legacy")

class EvaluationTests(unittest.TestCase):
    def test_one_to_one_coverage_and_precision(self):
        truth=[{"time":4,"label":"A"},{"time":16,"label":"B"},{"time":40,"label":"miss"}]
        clips=[core.Clip(0,20,90,[]),core.Clip(30,35,60,[])]
        r=evaluation.evaluate(clips,truth)
        self.assertEqual(r["matched"],1);self.assertEqual(r["covered"],2)
        self.assertAlmostEqual(r["precision"],.5)
        self.assertAlmostEqual(r["recall"],1/3,places=3)
        self.assertEqual(r["missed"],[truth[2]])
    def test_augmenting_path_maximum(self):
        # Wide clip can match both; short clip only the first. Must match both.
        truth=[{"time":2,"label":"A"},{"time":8,"label":"B"}]
        clips=[core.Clip(0,10,90,[],anchor=2),core.Clip(1,3,80,[],anchor=2)]
        r=evaluation.evaluate(clips,truth)
        self.assertEqual(r["matched"],2);self.assertEqual(r["f1"],1)
    def test_empty_and_tolerance(self):
        self.assertEqual(evaluation.evaluate([],[])["f1"],0)
        c=[core.Clip(0,2,40,[])];truth=[{"time":2.5,"label":"x"}]
        self.assertEqual(evaluation.evaluate(c,truth)["matched"],0)
        self.assertEqual(evaluation.evaluate(c,truth,1)["matched"],1)
        with self.assertRaises(ValueError):evaluation.evaluate(c,truth,20)

class FeatureTests(unittest.TestCase):
    def test_optional_numpy_parity(self):
        rng=random.Random(9)
        a=rng.randbytes(64*36);b=rng.randbytes(64*36)
        audio=array.array("h",(rng.randrange(-32768,32768) for _ in range(8011)))
        fast=(features.frame_change(a,b),features.audio_db(audio))
        with patch.object(features,"_np",None):
            slow=(features.frame_change(a,b),features.audio_db(audio))
        for x,y in zip(fast,slow):self.assertAlmostEqual(x,y,places=9)
    def test_flash_and_empty(self):
        self.assertEqual(features.audio_db([]),-90)
        self.assertEqual(features.frame_change(None,bytes(2304)),0)
        self.assertAlmostEqual(features.frame_change(bytes(2304),bytes([255])*2304),255*.42)

if __name__=="__main__":unittest.main()
