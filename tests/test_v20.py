import unittest, tempfile, shutil, subprocess, json, os
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, episodes, review

class EpisodeSpan(unittest.TestCase):
    def test_long_episode_uses_best_sustained_window(self):
        g=[0.]*120;v=g.copy()
        for i in range(20,65):g[i]=v[i]=.48
        for i in range(48,58):g[i]=v[i]=.88
        g[22]=v[22]=1.
        hits=episodes.combat(g,v,120,target=12)
        self.assertEqual(len(hits),1,hits)
        h=hits[0];self.assertEqual((h["start"],h["end"]),(20,65))
        self.assertGreaterEqual(h["focus_start"],48)
        self.assertLessEqual(h["focus_end"],58)
        self.assertTrue(h["focus_start"]<=h["time"]<h["focus_end"])
        self.assertEqual(h["active_seconds"],45)
    def test_short_gap_and_distinct_events(self):
        g=[0.]*90;v=g.copy()
        for start,end in [(10,15),(18,24),(31,38)]:
            g[start:end]=v[start:end]=[.8]*(end-start)
        h=episodes.combat(g,v,90)
        self.assertEqual([(x["start"],x["end"]) for x in h],[(10,24),(31,38)])
    def test_constant_noise_and_uncorroborated(self):
        self.assertEqual(episodes.combat([.8]*60,[.8]*60,60),[])
        g=[0.]*60;v=g.copy();g[10:20]=[1.]*10;v[25:35]=[1.]*10
        self.assertEqual(episodes.combat(g,v,60),[])
    def test_cancel_during_long_episode(self):
        calls=[]
        def check():
            calls.append(1)
            if len(calls)>5:raise core.Cancelled()
        g=[0.]*10+[.9]*3000+[0.]*30
        with self.assertRaises(core.Cancelled):episodes.combat(g,g,len(g),check=check)
    def test_pairing_is_local(self):
        h={"focus_start":10,"focus_end":16}
        early={"time":7,"start":6,"end":8,"strength":1}
        near={"time":19,"start":18,"end":20,"strength":.7}
        late={"time":30,"start":29,"end":31,"strength":1}
        self.assertIs(episodes.aftermath(h,[early,near,late]),near)
        self.assertIsNone(episodes.aftermath(h,[early,late]))

class Integration(unittest.TestCase):
    def fixture(self,length,max_clip,adaptive=True):
        m=core.Media("unused.mkv",80,320,180,[{},{}])
        game=[-70.]*80;motion=[0.]*80;mic=[-70.]*80;envelope=[-60.]*640
        game[20:28]=[-8.]*8;motion[20:28]=[60.]*8
        for i in (232,236,240):envelope[i:i+3]=[-15.]*3
        trace={};audit=[]
        with patch.object(core,"audio_levels",side_effect=[game,mic]),patch.object(core,"motion_levels",return_value=motion),patch.object(core,"mic_envelope",return_value=envelope):
            clips=core.analyze(m,0,1,6,length,adaptive=adaptive,max_clip=max_clip,detect_episodes=True,smart_context=True,trace=trace.update,audit=audit.extend)
        return clips,trace,audit
    def test_context_retains_reaction_when_possible(self):
        clips,trace,audit=self.fixture(15,18)
        c=next(x for x in clips if x.score_details.get("combat_points",0)>0)
        self.assertGreater(c.score_details["combat_focus_coverage"],.9)
        self.assertTrue(c.score_details["nearby_mic_reaction"])
        self.assertTrue(c.start<=trace["acoustic"][0]["time"]<=c.end)
        self.assertTrue(review.visible([c],"Реакции"))
        self.assertTrue(review.visible([c],"Игровые эпизоды"))
        self.assertEqual(len(review.visible([c,core.Clip(0,2,80,[])],"Эпизод + реакция")),1)
        self.assertLessEqual(c.end-c.start,18.001)
    def test_outside_clip_no_reaction_bonus(self):
        clips,trace,audit=self.fixture(4,4,False)
        c=next(x for x in audit if x["details"].get("combat_points",0)>0)
        self.assertFalse(c["details"]["nearby_mic_reaction"])
        self.assertEqual(c["details"]["acoustic_points"],0)
        self.assertLessEqual(c["end"]-c["start"],4.001)

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealEpisode(unittest.TestCase):
    def test_real_mkv_analysis_cli_trace(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"synthetic.mkv"
            # Original diagnostic pattern with a moving patch and two audio tracks.
            graph="drawbox=x=0:y=0:w=240:h=100:color=white:t=fill:enable='between(t,8,17.9)*lt(mod(t,1),0.5)'"
            game="0.35*sin(2*PI*440*t)*between(t,8,18)"
            mic="0.4*sin(2*PI*720*t)*(between(t,19,19.35)+between(t,19.55,19.9)+between(t,20.1,20.45))"
            core.run(core.ffmpeg("-f","lavfi","-i","color=size=320x180:rate=30:duration=38","-f","lavfi","-i",f"aevalsrc='{game}':s=8000:d=38","-f","lavfi","-i",f"aevalsrc='{mic}':s=8000:d=38","-vf",graph,"-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-preset","ultrafast","-c:a","pcm_s16le",src))
            trace=root/"trace.json";audit=root/"audit.json"
            import sys
            env=dict(os.environ,LOCALAPPDATA=d,XDG_DATA_HOME=d,HOME=d)
            proc=subprocess.run([sys.executable,"-m","pulseclip",str(src),"--game","0","--mic","1","--length","17","--count","2","--detect-episodes","--cpu","--trace-json",str(trace),"--audit-json",str(audit)],env=env,capture_output=True,text=True,encoding="utf-8")
            self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout)
            doc=json.loads(trace.read_text(encoding="utf-8"));spans=doc["signals"]["episodes"]
            self.assertEqual(len(spans),1,doc)
            self.assertAlmostEqual(spans[0]["start"],8,delta=1)
            self.assertAlmostEqual(spans[0]["end"],18,delta=1)
            rows=json.loads(audit.read_text(encoding="utf-8"))["candidates"]
            self.assertTrue(any(r["details"].get("nearby_mic_reaction") for r in rows),rows)
            self.assertTrue(any(r["details"].get("combat_focus_coverage",0)>.9 for r in rows))
