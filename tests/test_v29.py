import unittest, tempfile, threading
from pathlib import Path
from unittest.mock import patch, Mock
from pulseclip import playerkills,core,studio_worker,storage
from pulseclip.cache import fingerprint
class TestPreflight(unittest.TestCase):
    def setUp(self):self.m=core.Media("fake.mp4",100,1920,1080,[])
    def test_refuses_entire_stats_panel(self):
        with patch.object(playerkills,"read_roi_at") as read:
            r=playerkills.preflight(self.m,(.005,.05,.14,.10))
            self.assertFalse(r["ok"]);read.assert_not_called()
    def test_rejects_zero_readings(self):
        with patch.object(playerkills,"read_roi_at",return_value=None):
            r=playerkills.preflight(self.m,playerkills.DOTA_LEFT_ROI,at=20)
            self.assertFalse(r["ok"]);self.assertEqual(r["readable"],0)
    def test_good_sample_gpu_fallback(self):
        def read(m,roi,t,stop=None,*,gpu=False):
            return None if gpu else (int(t)//10,0,0)
        with patch.object(playerkills,"read_roi_at",side_effect=read):
            r=playerkills.preflight(self.m,playerkills.DOTA_LEFT_ROI,at=20,gpu=True)
            self.assertTrue(r["ok"]);self.assertFalse(r["gpu"])
            self.assertIn("CPU",r["note"])
    def test_successful_gpu_preflight(self):
        with patch.object(playerkills,"read_roi_at",return_value=(2,0,1)):
            r=playerkills.preflight(self.m,playerkills.DOTA_LEFT_ROI,gpu=True)
            self.assertTrue(r["ok"]);self.assertTrue(r["gpu"])
    def test_worker_stops_before_scan(self):
        with tempfile.TemporaryDirectory() as td,patch.object(storage,"ROOT",Path(td)/"state"):
            p=Path(td)/"fake.mkv";p.write_bytes(b"sample")
            m=core.Media(str(p),100,1920,1080,[])
            job={"kind":"analyze","mode":"ocr","media":m.__dict__,"identity":fingerprint(p),"roi":[.005,.05,.14,.10],"cache":False}
            with patch.object(playerkills,"scan") as scan:
                r=studio_worker.execute(job,threading.Event(),lambda p,s:None,lambda s:None)
                scan.assert_not_called();self.assertEqual(r["clips"],[]);self.assertIn("таблица",r["note"])
    def test_quick_check_one_valid_frame(self):
        with patch.object(playerkills,"read_roi_at",side_effect=[(2,0,0),None]):
            r=playerkills.preflight(self.m,playerkills.DOTA_LEFT_ROI,at=20,quick=True)
            self.assertTrue(r["ok"]);self.assertEqual(r["samples"][0]["value"],[2,0,0])
if __name__=="__main__":unittest.main()
