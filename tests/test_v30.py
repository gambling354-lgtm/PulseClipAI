import time, unittest
from unittest.mock import patch
from pulseclip.preview_geometry import fit_box
from pulseclip.embedded_player import EmbeddedSession,PlayerUnavailable

class FakePlayer:
    instances=[]
    def __init__(self,handle,source,start,end):
        self.at=start;self.end=end;self.closed=False;self.paused=False;self.vol=None;self.handle=handle;self.__class__.instances.append(self)
    def play(self):pass
    def state(self):return 4 if self.paused else 3
    def time(self):
        if not self.paused:self.at+=.10
        return self.at
    def pause(self,value):self.paused=value
    def volume(self,value):self.vol=value
    def close(self):self.closed=True

class TestPreview(unittest.TestCase):
    def test_fill_16_9(self):self.assertEqual(fit_box(1500,900,1920,1080),(1500,844))
    def test_tall_no_stretch(self):self.assertEqual(fit_box(1000,1000,1080,1920),(506,900))
    def test_minimum_and_cap(self):
        self.assertEqual(fit_box(0,0),(1,1))
        self.assertEqual(fit_box(4000,3000),(1600,900))
    def test_embedded_session_clip_boundary(self):
        s=EmbeddedSession(123,"test.mkv",3,3.4,backend=FakePlayer)
        self.assertTrue(s.done.wait(3))
        self.assertTrue(FakePlayer.instances[-1].closed)
        self.assertEqual(s.last_time,3.4)
        self.assertEqual(FakePlayer.instances[-1].handle,123)
    def test_pause_resume_and_stop(self):
        s=EmbeddedSession(123,"test.mkv",3,100,backend=FakePlayer)
        self.assertEqual(s.events.get(timeout=2)[0],"started")
        self.assertTrue(s.toggle());time.sleep(.12)
        self.assertTrue(FakePlayer.instances[-1].paused)
        self.assertFalse(s.toggle());s.set_volume(35);time.sleep(.12)
        self.assertEqual(FakePlayer.instances[-1].vol,35)
        s.stop();self.assertTrue(s.done.wait(3));self.assertTrue(FakePlayer.instances[-1].closed)
    def test_unavailable_reports_error_and_done(self):
        def fail(*args):raise PlayerUnavailable("no VLC")
        s=EmbeddedSession(123,"test.mkv",0,10,backend=fail)
        self.assertTrue(s.done.wait(3))
        self.assertEqual(s.events.get_nowait(),("error","no VLC"))
        self.assertEqual(s.events.get_nowait()[0],"done")

if __name__=="__main__":unittest.main()
