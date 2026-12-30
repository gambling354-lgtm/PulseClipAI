import itertools, math, random, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import clipcontext, core, review, storage

def seg(a,b,text="фраза",words=None):return {"start":a,"end":b,"text":text,"words":words or []}

class ContextTests(unittest.TestCase):
    def test_speech_index_overlaps(self):
        rows=[seg(0,20),seg(2,3),seg(15,18),seg(30,31)]
        idx=clipcontext.SpeechIndex(rows)
        self.assertEqual(idx.query(10,16),[rows[0],rows[2]])
        self.assertEqual(idx.query(20,30),[])
    def test_complete_reaction_and_caps(self):
        idx=clipcontext.SpeechIndex([seg(9,13),seg(20,24)])
        a,b,d=clipcontext.refine(17,(10,22),12,40,idx,[(12,21,1)],15)
        self.assertEqual((a,b),(9,24))
        self.assertEqual(d["context_cuts_before"],2);self.assertEqual(d["context_cuts_after"],0)
        self.assertEqual(d["context_coverage"],1)
        a,b,d=clipcontext.refine(17,(10,22),12,40,idx,[(12,21,1)],10)
        self.assertLessEqual(b-a,10+1e-8);self.assertTrue(a<=17<=b)
    def test_reaction_span_adjacent_not_far(self):
        index=clipcontext.SpeechIndex([seg(1,2),seg(10,12),seg(12.4,14),seg(14.5,15),seg(25,26)])
        self.assertEqual(clipcontext.reaction_span(index,13,9),(10,15,1.3))
        self.assertIsNone(clipcontext.reaction_span(index,21,9))
    def test_random_bounds(self):
        rng=random.Random(44)
        for _ in range(150):
            d=rng.uniform(3,180);t=rng.uniform(.01,d-.01);target=rng.uniform(2,35);cap=rng.uniform(1,30)
            rows=[seg(max(0,t-2),min(d,t+2))]
            a,b,_=clipcontext.refine(t,(max(0,t-5),min(d,t+5)),target,d,clipcontext.SpeechIndex(rows),[(max(0,t-3),min(d,t+4),1)],cap)
            self.assertTrue(0<=a<b<=d+1e-9,(a,b,d))
            self.assertLessEqual(b-a,min(target*1.60,cap,d)+1e-8)
            self.assertTrue(a-.006<=t<=b+.006,(a,b,t))
    def test_analyze_preserves_speech_and_flag(self):
        m=core.Media("unused",50,320,180,[{}])
        utter=[seg(19,22,"Ничего себе!"),seg(22.5,24,"Что это было?")]
        kwargs=dict(game_track=None,mic_track=0,count=2,length=5,use_speech=True,adaptive=True,min_score=0,max_clip=7)
        with patch.object(core,"audio_levels",return_value=[-70.]*50),patch.object(core,"motion_levels",return_value=[0.]*50),patch.object(core,"speech_segments",return_value=utter):
            old=core.analyze(m,**kwargs)
            new=core.analyze(m,**kwargs,smart_context=True)
            fixed=core.analyze(m,**dict(kwargs,adaptive=False),smart_context=True)
        self.assertTrue(old and new)
        self.assertTrue(any(c.start<=19 and c.end>=24 for c in new),new)
        self.assertTrue(any(c.score_details.get("context_coverage")==1 for c in new))
        self.assertTrue(all(c.end-c.start<=7+1e-8 for c in new))
        self.assertFalse(any("context_coverage" in c.score_details for c in fixed))

class MontagePlanTests(unittest.TestCase):
    def test_overlap_and_hook(self):
        c=[core.Clip(0,10,75,[]),core.Clip(5,15,90,[]),core.Clip(20,30,95,[])]
        p=review.montage_plan(c,20)
        self.assertEqual(p["selected"],[1,2]);self.assertEqual(p["duration"],20)
        self.assertIn("Пересекается",p["decisions"][0]["reason"])
        self.assertEqual(review.montage_plan(c,20,"hook")["selected"],[2,1])
        self.assertEqual(review.montage_plan(c)["selected"],[1,2])
    def test_exact_against_bruteforce(self):
        r=random.Random(12)
        for _ in range(35):
            c=[core.Clip(a:=r.randrange(0,20),a+r.randrange(1,8),r.randrange(1,100),[],favorite=bool(r.randrange(2))) for i in range(8)]
            b=r.randrange(1,22)
            p=review.montage_plan(c,b);ids=p["selected"]
            def utility(ids):return sum(c[i].score+30*c[i].favorite for i in ids)
            legal=[]
            for n in range(9):
                for ix in itertools.combinations(range(8),n):
                    if sum(c[i].end-c[i].start for i in ix)<=b and all(c[i].end<=c[j].start or c[j].end<=c[i].start for i,j in itertools.combinations(ix,2)):legal.append(ix)
            self.assertEqual(utility(ids),max(map(utility,legal)))
            self.assertTrue(all(c[i].end<=c[j].start for i,j in zip(ids,ids[1:])))
    def test_budget_and_defaults(self):
        self.assertEqual(review.montage_plan([core.Clip(0,3.01,99,[])],3)["selected"],[])
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            self.assertTrue(storage.settings()["smart_context"])

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealMontage(unittest.TestCase):
    def test_hook_order_export(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mp4";out=root/"out.mp4"
            # Original diagnostic red/blue color cards, verify actual frame ordering.
            core.run(core.ffmpeg("-f","lavfi","-i","color=red:size=320x180:rate=30:duration=2","-f","lavfi","-i","color=blue:size=320x180:rate=30:duration=2","-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0[v]","-map","[v]","-c:v","libx264",src))
            m=core.probe(src);clips=[core.Clip(0,1.8,40,[]),core.Clip(2,3.8,90,[])]
            chosen=review.montage_selection(clips,4,"hook")
            self.assertEqual(chosen,[clips[1],clips[0]])
            core.export_montage(m,chosen,out,audio_track=None,nvenc=False,resolution="720",fps=30,quality="fast",verify_decode=True)
            self.assertAlmostEqual(core.probe(out).duration,3.6,delta=.1)
            def rgb(at):
                return core.run(core.ffmpeg("-ss",str(at),"-i",out,"-frames:v","1","-vf","crop=10:10,scale=1:1,format=rgb24","-f","rawvideo","pipe:1"))
            first=rgb(.5);second=rgb(2.4)
            self.assertGreater(first[2],first[0]+80);self.assertGreater(second[0],second[2]+80)

class SpeechReuseTests(unittest.TestCase):
    def test_partial_phrase_word_timing(self):
        from pulseclip import editing
        words=[{"start":1,"end":2,"word":" первая"},{"start":2.1,"end":3,"word":" вторая"},{"start":3.1,"end":4,"word":" третья"}]
        s=seg(1,4,"первая вторая третья",words)
        self.assertEqual(editing.clip_segments([s],2.05,3.05),[{"start":2.1-2.05,"end":3-2.05,"text":"вторая"}])
        self.assertEqual(editing.captions([s],2.05,3.05,False)[0]["text"],"вторая")
        self.assertEqual(editing.clip_segments([s],0,5)[0]["text"],s["text"])
        self.assertEqual(editing.clip_segments([seg(1,4,"ручная реплика")],2,3)[0]["text"],"ручная реплика")
    def test_speech_reuse_trace_and_saved_clips(self):
        a,b=seg(1,3,"одна"),seg(3,5,"другая")
        clips=[core.Clip(0,4,50,[],segments=[a]),core.Clip(2,6,50,[],segments=[a,b]),core.Clip(0,6,50,[],segments=[seg(2,4,"ручная правка")],captions_edited=True)]
        self.assertEqual(review.available_speech({},clips,2,4),[a,b])
        self.assertEqual(review.available_speech({"speech":[b]},clips,2,4),[b])
