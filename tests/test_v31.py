import unittest
from pulseclip.trim_editor import TrimModel
class TestTrimModel(unittest.TestCase):
    def test_context_for_long_source(self):
        m=TrimModel(3900,1200,1240)
        self.assertLess(m.lo,1200);self.assertGreater(m.hi,1240)
        self.assertLess(m.hi-m.lo,200)
    def test_edges_and_source_clamp(self):
        m=TrimModel(80,10,20)
        self.assertEqual(m.move("start",-8),(0,20))
        self.assertEqual(m.move("end",100),(0,80))
        m.move("start",100);self.assertAlmostEqual(m.end-m.start,.1)
    def test_time_pixel_inverse(self):
        m=TrimModel(3900,1200,1250)
        t=1224.75
        self.assertAlmostEqual(m.time_at(m.x_at(t,600),600),t)
    def test_zoom_full_and_focus(self):
        m=TrimModel(120,20,40);m.full();self.assertEqual((m.lo,m.hi),(0,120))
        m.zoom(.5);self.assertAlmostEqual(m.hi-m.lo,60)
        m.focus();self.assertLess(m.lo,20);self.assertGreater(m.hi,40)
    def test_reveal_extended_boundaries(self):
        m=TrimModel(1000,100,120);m.move("end",250);m.reveal()
        self.assertGreaterEqual(m.hi,250)
    def test_invalid_input(self):
        with self.assertRaises(ValueError):TrimModel(10,9,2)
if __name__=="__main__":unittest.main()
