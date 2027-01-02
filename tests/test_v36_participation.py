"""Actual KDA/OBS source-time participation, distinct from kill counts."""
import tempfile,unittest,shutil
from dataclasses import asdict,replace
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,playerkills,participation as p,highlight_plan as h,gsi,storage,studio_worker,reconcile
from pulseclip.cache import fingerprint

def row(t,kind="assist",count=1,source="OCR K/D/A",uncertainty=1):
    return dict(time=t,kind=kind,count=count,source=source,uncertainty=uncertainty)
def track(rows,step=1):
    tr=playerkills.KdaTracker(step=step)
    for i,v in enumerate(rows):tr.observe(i*step,v)
    return tr
def kills(*ts):return playerkills.build_clips([playerkills.Kill(t) for t in ts],600)
def combat(a,b):return dict(start=a,end=b,strength=.85,contrast=.3,active_seconds=(b-a)*.8)

class TrackerTests(unittest.TestCase):
    def test_assists_and_deaths_not_kills(self):
        tr=track([(0,0,0)]*4+[(0,0,1)]*4+[(0,1,1)]*4+[(0,1,2)]*4)
        self.assertEqual(tr.events,[])
        self.assertEqual([(r["time"],r["kind"]) for r in tr.participation.events],[(4,"assist"),(8,"death"),(12,"assist")])
    def test_one_frame_glitch_rejected(self):
        tr=track([(0,0,0)]*4+[(0,0,2)]+[(0,0,0)]*4)
        self.assertEqual(tr.participation.events,[])
    def test_two_frames_not_enough(self):
        tr=track([(0,0,0)]*4+[(0,0,2)]*2+[(0,0,0)]*4)
        self.assertEqual(tr.participation.events,[])
    def test_long_gap_no_invented_timestamp(self):
        tr=track([(0,0,0)]*4+[None]*10+[(0,0,2)]*4+[(0,0,3)]*4)
        self.assertEqual([(r["time"],r["count"]) for r in tr.participation.events],[(18,1)])
    def test_implausible_jump_and_reset(self):
        tr=track([(0,0,0)]*4+[(0,0,90)]*7+[(0,0,0)]*7+[(0,0,1)]*4)
        self.assertEqual([(r["time"],r["count"]) for r in tr.participation.events],[(18,1)])
    def test_kills_unchanged(self):
        tr=track([(0,0,0)]*4+[(1,0,1)]*4+[(2,0,2)]*4)
        self.assertEqual([(e.time,e.count) for e in tr.events],[(4,1),(8,1)])
        self.assertEqual(len(tr.participation.events),2)
    def test_one_missing_between_three_confirmations(self):
        tr=track([(0,0,0)]*4+[(0,0,1),None,(0,0,1),(0,0,1)])
        self.assertEqual([(r["time"],r["count"]) for r in tr.participation.events],[(4,1)])
    def test_two_missing_no_old_event_timestamp(self):
        tr=track([(0,0,0)]*4+[(0,0,1),None,None,(0,0,1),(0,0,1),(0,0,1)])
        # Only subsequent stable readings can establish the time; uncertainty
        # covers the gap, never reuses a discarded candidate's earlier anchor.
        self.assertEqual([(r["time"],r["uncertainty"]) for r in tr.participation.events],[(7,4)])
    def test_stress_100_long_recordings(self):
        from random import Random
        assists=[200,211,520,532,544,1000,1020,1500,1510,1520,2000,2010,2400,2415,3000,3010,3510,3520,3530]
        kills=[160,545,900,1440,2014,2800,3400];deaths=[700,1030,1523,2700,3523]
        matched=false=0
        for seed in range(100):
            rng=Random(seed);tr=p.Tracker(1);k=d=a=0
            for t in range(3900):
                k+=t in kills;d+=t in deaths;a+=t in assists
                value=k,d,a
                if rng.random()<.05:value=None
                elif rng.random()<.01:value=(k,d,min(99,a+60))
                tr.observe(t,value)
            found=[r["time"] for r in tr.events if r["kind"]=="assist"]
            matched+=sum(any(abs(a-b)<=4 for b in found) for a in assists)
            false+=sum(not any(abs(a-b)<=4 for a in assists) for b in found)
        self.assertGreaterEqual(matched,1850)
        self.assertEqual(false,0)
    def test_malformed_and_duplicate_rows(self):
        self.assertEqual(p.validate([row(10),row(10),row(float("nan")),row(21,kind="kill"),row(23,count=True),row(500),row(29,uncertainty=8)],100),[row(10)])

class PlanTests(unittest.TestCase):
    def test_support_fight_without_kill(self):
        out,n=p.plan([], [row(100),row(116),row(121,"death")],[],600)
        self.assertEqual(n,1);c=out[0]
        self.assertLessEqual(c.start,82);self.assertGreaterEqual(c.end,138)
        self.assertEqual(c.score_details["player_assists"],2)
        self.assertEqual(c.score_details["player_deaths"],1)
        self.assertNotIn("player_kills",c.score_details)
    def test_single_assist_needs_evidence(self):
        self.assertEqual(p.plan([], [row(100)],[],600),([],0))
        out,n=p.plan([], [row(100)],[combat(93,117)],600)
        self.assertEqual(n,1);self.assertGreaterEqual(out[0].end,124)
    def test_death_only_not_selected(self):
        self.assertEqual(p.plan([], [row(100,"death"),row(110,"death")],[combat(90,120)],600),([],0))
    def test_assist_near_kill_adds_context_not_duplicate(self):
        out,n=p.plan(kills(100),[row(108),row(110)],[],600)
        self.assertEqual(n,0);self.assertEqual(len(out),1)
        self.assertEqual(out[0].score_details["player_kills"],1)
        self.assertEqual(out[0].score_details["player_assists"],2)
        self.assertGreaterEqual(out[0].end,124)
    def test_assist_in_padding_not_linked_without_evidence(self):
        out,n=p.plan(kills(100),[row(80),row(82)],[],600)
        self.assertEqual(n,1);self.assertEqual(len(out),2)
        self.assertEqual(sum(c.score_details.get("player_kills",0) for c in out),1)
    def test_voice_correlated_with_support_fight(self):
        out,_=p.plan([], [row(100),row(112)],[],600)
        v=core.Clip(103,130,90,[],anchor=114,score_details={"voice_reaction":True,"voice_start":113,"voice_end":116,"voice_role":"Микрофон"})
        result=h.voice(out,[v],600)
        self.assertEqual(len(result),1)
        self.assertTrue(result[0].score_details["has_voice_reaction"])
    def test_review_only_matches_same_series(self):
        a,_=p.plan([], [row(100),row(110)],[],600)
        b,_=p.plan([], [row(101),row(111)],[],600)
        c,_=p.plan([], [row(100),row(110),row(115)],[],600)
        a[0].rating=-1
        self.assertEqual(reconcile.restore(b,a,600)[1]["restored"],1)
        self.assertEqual(reconcile.restore(c,a,600)[1]["preserved"],1)
    def test_budget_not_kill_count(self):
        exact=kills(50,300)
        out,n=p.plan(exact,[row(100),row(110),row(180),row(190)],[],600,limit=1)
        self.assertEqual(n,1);self.assertEqual(sum(c.score_details.get("player_kills",0) for c in out),2)

class GsiTests(unittest.TestCase):
    def test_gsi_assists_persist_and_gaps_rejected(self):
        rows=[gsi.Snapshot(i+.1,"123",gsi.POST if i==12 else gsi.PLAY,i,0,int(i>=9),int(i>=4)+int(i>=7),100,True,74) for i in range(13)]
        anchors=[(i,float(i)) for i in range(15)]
        data=gsi.summarize(rows,anchors)
        self.assertTrue(data["complete"]);self.assertEqual(data["events"],[])
        self.assertEqual([r["kind"] for r in data["participation"]],["assist","assist","death"])
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"record.mkv";src.write_bytes(b"synthetic")
            gsi.save(d,src,data);self.assertEqual(gsi.load(d,fingerprint(src),14)["participation"],data["participation"])
        self.assertEqual(gsi.summarize([rows[0],rows[7]],anchors)["participation"],[])
    def test_worker_gsi_no_kill_assists(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            src=Path(d)/"fake.mkv";src.write_bytes(b"synthetic")
            media=core.Media(str(src),600,1920,1080,[])
            gsi.save(storage.ROOT,src,{"version":1,"duration":600,"complete":True,"events":[],"participation":[row(100,source="Dota GSI + OBS"),row(115,source="Dota GSI + OBS")]})
            with patch.object(core,"analyze",return_value=[]),patch("pulseclip.voice_reactions.analyze",return_value=[]):
                r=studio_worker.execute({"kind":"analyze","mode":"hybrid","media":asdict(media),"identity":fingerprint(src),"cache":False,"prefs":{"personalize":False}},None,lambda *a:None,lambda s:None)
            self.assertEqual(len(r["clips"]),1)
            self.assertEqual(r["clips"][0]["score_details"]["player_assists"],2)
            self.assertNotIn("player_kills",r["clips"][0]["score_details"])

class CacheMigration(unittest.TestCase):
    def run_migration(self,fail=False):
        from pulseclip.cache import FeatureCache
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            src=Path(d)/"fake.mkv";src.write_bytes(b"synthetic")
            m=core.Media(str(src),600,1920,1080,[]);roi=list(playerkills.DOTA_LEFT_ROI)
            cache=FeatureCache(storage.ROOT/"cache",src);key=["player-kda-v10",roi,1.]
            old={"events":[asdict(playerkills.Kill(30))],"stats":{"frames":600,"readable":550,"resets":0}}
            cache.put(key,old)
            job={"kind":"analyze","mode":"hybrid","media":asdict(m),"identity":fingerprint(src),"roi":roi,"cache":True,"prefs":{"personalize":False}}
            new={"frames":600,"readable":550,"resets":0,"participation":[row(100),row(110)],"participation_schema":2}
            def scan(*a,**kw):
                if fail:raise core.MediaError("Synthetic OCR failure")
                return [playerkills.Kill(30)],new
            with patch.object(playerkills,"preflight",return_value={"ok":True,"gpu":False,"note":"ok"}),patch.object(playerkills,"scan",side_effect=scan) as called,patch.object(core,"analyze",return_value=[]),patch("pulseclip.voice_reactions.analyze",return_value=[]):
                r=studio_worker.execute(job,None,lambda *a:None,lambda s:None)
                self.assertEqual(sum(c["score_details"].get("player_kills",0) for c in r["clips"]),1)
                if fail:
                    self.assertIn("восстановлены",r["note"]);self.assertEqual(cache.get(key),old)
                else:
                    self.assertEqual(len(r["clips"]),2)
                    self.assertIn("participation",cache.get(key)["stats"])
                    again=studio_worker.execute(job,None,lambda *a:None,lambda s:None)
                    self.assertEqual(len(again["clips"]),2)
                called.assert_called_once()
    def test_old_cache_migrates_once(self):self.run_migration()
    def test_failed_migration_retains_old_kills(self):self.run_migration(True)

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("tesseract"),"FFmpeg + OCR required")
class Media(unittest.TestCase):
    def test_real_ocr_support_fight(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"support.mkv"
            vf="drawbox=x=0:y=50:w=220:h=50:color=0x30445a:t=fill,"+",".join(f"drawtext=text='{val}':fontsize=19:fontcolor=white:x=80:y=62:enable='{when}'" for val,when in [("0/0/0","lt(t,7)"),("0/0/1","between(t,7,14.999)"),("0/0/2","gte(t,15)")])
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=s=1920x1080:r=8:d=24","-vf",vf,"-c:v","libx264","-preset","ultrafast","-threads","2",src),timeout=90)
            m=core.probe(src);events,stats=playerkills.scan(m,playerkills.DOTA_LEFT_ROI)
            self.assertEqual(events,[])
            self.assertEqual([(r["time"],r["count"]) for r in stats["participation"]],[(7,1),(15,1)])
            out,n=p.plan([],stats["participation"],[],m.duration)
            self.assertEqual(n,1);self.assertEqual(out[0].score_details["player_assists"],2)

if __name__=="__main__":unittest.main()
