import unittest, math
from pulseclip import timeline,clipedit,core,review,editing

class Timeline(unittest.TestCase):
    def test_long_zoom_roundtrip_and_scroll(self):
        v=timeline.View(7200)
        self.assertEqual(v.fractions(),(0,1))
        v.set_zoom(200,3600)
        self.assertEqual(v.span,36)
        self.assertEqual(v.at(500,1000),3600)
        self.assertEqual(v.x(3600,1000),500)
        v.scroll("scroll",1,"pages")
        self.assertAlmostEqual(v.start,3600-18+36*.85)
        v.scroll("moveto",1)
        self.assertEqual(v.end,7200)
        self.assertEqual(v.at(1000,1000),7200)
        v.ensure(12)
        self.assertEqual(v.start,0)
        self.assertTrue(v.visible(12))
        self.assertTrue(all(0<=x<=1000 and 0<=t<=36 for x,t in v.ticks(1000)))
    def test_short_sources_and_interval(self):
        v=timeline.View(2.1,200)
        self.assertEqual(v.span,2.1)
        self.assertEqual(v.interval(-1,5,100),(0,100))
        self.assertIsNone(v.interval(3,4,100))
        self.assertEqual(v.at(-3,100),0)
        self.assertEqual(v.at(999,100),2.1)
        with self.assertRaises(ValueError):timeline.View(float("nan"))
    def test_spike_preserved_zoomed_and_overview(self):
        data=[0.]*7200;data[4120]=1
        v=timeline.View(7200)
        self.assertEqual(max(y for x,y in v.envelope(data,400)),1)
        v.set_zoom(100,4120)
        self.assertEqual(max(y for x,y in v.envelope(data,500)),1)
        v.pan(0)
        self.assertEqual(max(y for x,y in v.envelope(data,500)),0)
        self.assertEqual(v.envelope([],500),[])

class Editor(unittest.TestCase):
    def test_split_preserves_word_times_and_rating_on_anchor_side(self):
        c=core.Clip(10,20,90,["OCR"],category="Событие Dota",anchor=16,signals=[.8,.4,.7],favorite=True,rating=1,segments=[
            {"start":11,"end":17,"text":"начало конец","words":[{"start":11,"end":12,"word":"начало"},{"start":16,"end":17,"word":" конец"}]}],framing={"layout":"crop","position":[.2,.3]},framing_edited=True)
        a,b=clipedit.split(c,15)
        self.assertEqual((a.start,a.end,b.start,b.end),(10,15,15,20))
        self.assertEqual((a.score,b.score),(0,90))
        self.assertEqual((a.rating,b.rating),(0,1));self.assertFalse(a.favorite);self.assertTrue(b.favorite)
        self.assertEqual(a.transcript,"начало");self.assertEqual(b.transcript,"конец")
        self.assertEqual(b.segments[0]["words"][0]["start"],16)
        self.assertTrue(a.manual and b.manual)
        a.framing["position"][0]=.8
        self.assertEqual(c.framing["position"][0],.2)
        self.assertEqual(editing.captions(b.segments,b.start,b.end)[0]["start"],1)
    def test_split_untimed_caption_crossing_boundary(self):
        c=core.Clip(0,10,20,[],segments=[{"start":3,"end":7,"text":"фраза"}],captions_edited=True)
        a,b=clipedit.split(c,5)
        self.assertEqual((a.segments[0]["start"],a.segments[0]["end"]),(3,5))
        self.assertEqual((b.segments[0]["start"],b.segments[0]["end"]),(5,7))
        self.assertTrue(b.captions_edited)
        for t in (0,.4,9.7,float("nan")):
            with self.assertRaises(ValueError):clipedit.split(c,t)
    def test_undo_redo_and_branch(self):
        stack=review.UndoStack();a=[core.Clip(0,10,70,[])];b=clipedit.split(a[0],5)
        stack.push(a)
        self.assertEqual(stack.undo(b),a)
        self.assertEqual(stack.redo(a),b)
        self.assertEqual(stack.undo(b),a)
        stack.push(a)
        self.assertIsNone(stack.redo(b))
        stack.clear();self.assertIsNone(stack.undo(a))
