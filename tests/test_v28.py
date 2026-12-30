import unittest
from unittest.mock import patch, Mock
from pulseclip import playerkills,core
from pulseclip.studio import Studio
class TestCurrentHud(unittest.TestCase):
    def test_left_preset_precedes_generic_search(self):
        media=core.Media("test.mp4",100,2560,1440,[])
        with patch.object(playerkills,"read_roi_at",side_effect=[(0,0,0),(1,0,0),(1,0,1),(3,0,1),(3,1,1)]),patch.object(playerkills,"_discover_region") as fallback:
            self.assertEqual(playerkills.discover(media),playerkills.DOTA_LEFT_ROI)
            fallback.assert_not_called()
    def test_ambiguous_left_falls_back_to_both_regions(self):
        media=core.Media("test.mp4",90,1920,1080,[])
        with patch.object(playerkills,"read_roi_at",return_value=None),patch.object(playerkills,"_discover_region",side_effect=[None,(.8,.05,.1,.04)]) as fallback:
            self.assertEqual(playerkills.discover(media),(.8,.05,.1,.04))
            self.assertEqual(fallback.call_count,2)
    def test_roi_scaled_coordinates(self):
        roi=playerkills.DOTA_LEFT_ROI
        self.assertEqual(playerkills._pixels(core.Media("x",1,1920,1080,[]),roi),(69,58,149,24))
        self.assertEqual(playerkills._pixels(core.Media("x",1,2560,1440,[]),roi),(92,77,199,33))
    def test_failed_result_does_not_show_old_clips(self):
        fake=Mock();fake.clips=[core.Clip(0,20,99,[])];fake.analysis_had_previous=False;fake.status.get.return_value="Найдено: 0"
        Studio.analyzed(fake,{"roi":None,"source":"OCR K/D/A","stats":{},"clips":[],"note":"Не найдено"})
        self.assertEqual(fake.clips,[])
        fake.refresh.assert_called_once()
        fake.notes.set.assert_called_once_with("Не найдено\nСтарые клипы скрыты, но сохранены в истории.")
    def test_local_contrast_shape(self):
        try:import numpy as np
        except ImportError:self.skipTest("NumPy absent")
        a=np.full((50,200),190,dtype=np.uint8);a[10:30,40:44]=255
        data=playerkills._local_contrast(a.tobytes(),200,50)
        self.assertEqual(len(data),10000)
        self.assertEqual(data[0],0)
        self.assertEqual(data[15*200+41],255)
if __name__=="__main__":unittest.main()
