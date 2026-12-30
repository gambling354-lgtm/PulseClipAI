import os, tempfile, time, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import playerkills as k, core, studio_worker, storage
from pulseclip.cache import fingerprint
from pulseclip.studio_process import Job

class TestPlayerKills(unittest.TestCase):
    def test_parser(self):
        self.assertEqual(k.parse_kda(" 12 / 3 / 18\n"),(12,3,18))
        self.assertIsNone(k.parse_kda("12/3/18 1/2/3"))
        self.assertIsNone(k.parse_kda("100/1/1"))
    def test_death_assist_not_kill(self):
        t=k.KdaTracker()
        for i,v in enumerate([(0,0,0)]*2+[(0,1,1)]*2+[(1,1,1)]*2+[(1,1,5)]*2):t.observe(i,v)
        self.assertEqual([(e.time,e.count) for e in t.events],[(4,1)])
    def test_spurious_ocr_and_gap(self):
        t=k.KdaTracker()
        for i,v in enumerate([(3,2,1)]*2+[(9,2,1),(3,2,1)]+[None]*20+[(4,2,1)]*2+[(5,2,1)]*2):t.observe(i,v)
        self.assertEqual(len(t.events),1);self.assertEqual(t.events[0].count,1)
    def test_persistent_reset(self):
        t=k.KdaTracker()
        for i,v in enumerate([(6,2,1)]*3+[(0,0,0)]*6+[(1,0,0)]*2):t.observe(i,v)
        self.assertEqual(t.resets,1);self.assertEqual(len(t.events),1)
    def test_log_filters_nonhero_and_other_player(self):
        data={"players":[{"kills_log":[{"time":5,"key":"npc_dota_hero_axe"},{"time":8,"key":"npc_dota_creep"},{"time":-20,"key":"npc_dota_hero_axe"}]},{"kills_log":[{"time":90,"key":"npc_dota_hero_lina"}]}]}
        events=k.match_kills(data,0,10,120)
        self.assertEqual([x.time for x in events],[15])
    def test_context_all_kills(self):
        events=[k.Kill(i) for i in [3,20,40,60,80,100,150,190]]
        clips=k.build_clips(events,200)
        self.assertEqual(sum(c.score_details["player_kills"] for c in clips),len(events))
        self.assertTrue(all(any(c.start<=e.time<=c.end for c in clips) for e in events))
        self.assertTrue(all(c.end-c.start<=101 for c in clips))
    def test_roi_validation(self):
        with self.assertRaises(ValueError):k.validate_roi([0,0,1,1])
        self.assertEqual(k.validate_roi([.8,.1,.1,.02]),(.8,.1,.1,.02))
    def test_discovery_ambiguous_line(self):
        tsv="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t10\t20\t100\t15\t90\t0/0/0\n"
        self.assertEqual(len(k._tsv_candidates(tsv,800,400,(.48,0,.52,.25))),1)

def wait(job,timeout=60):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:e=job.events.get(timeout=.1)
        except Exception:continue
        if e["kind"] in ("done","cancel","error"):return e
    job.cancel();raise AssertionError("Worker timeout")

class TestWorker(unittest.TestCase):
    def test_error_returns_and_cancel_on_launch(self):
        j=Job({"kind":"load","path":"not-a-real-video.mkv"})
        self.assertEqual(wait(j)["kind"],"error")
        self.assertTrue(j.finished.wait(5))
        j=Job({"kind":"load","path":"not-a-real-video.mkv"});j.cancel()
        self.assertIn(wait(j)["kind"],{"error","cancel"})
        self.assertTrue(j.finished.wait(5))
    def test_worker_match_and_preserve_old_on_no_kills(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"file.mkv";src.write_bytes(b"synthetic identity")
            m=core.Media(str(src),120,1920,1080,[])
            with patch.object(storage,"ROOT",Path(d)/"state"):
                payload={"kind":"analyze","media":m.__dict__,"identity":fingerprint(src),"mode":"match","match":{"players":[{"kills_log":[{"time":60,"key":"npc_dota_hero_axe"}]}]},"player":0,"offset":0}
                result=studio_worker.execute(payload,threading.Event(),lambda p,s:None,lambda s:None)
                self.assertEqual(result["clips"][0]["start"],38)
                self.assertEqual(result["clips"][0]["end"],78)
                self.assertEqual(len(storage.stored(str(src))),1)
                payload["match"]["players"][0]["kills_log"]=[]
                result=studio_worker.execute(payload,threading.Event(),lambda p,s:None,lambda s:None)
                self.assertEqual(result["clips"],[])
                self.assertEqual(len(storage.stored(str(src))),1)

if __name__=="__main__":unittest.main()
