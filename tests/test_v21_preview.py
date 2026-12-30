import concurrent.futures,unittest
from pulseclip import preview_cache,queuepolicy

class Cache(unittest.TestCase):
    def test_bytes_and_lru(self):
        c=preview_cache.PreviewCache(8,3)
        c.put("a",b"1234");c.put("b",b"1234")
        self.assertEqual(c.get("a"),b"1234")
        c.put("c",b"12")
        self.assertIsNone(c.get("b"));self.assertEqual(c.size,6)
        c.put("a",b"1");self.assertEqual(c.size,3)
        self.assertFalse(c.put("huge",b"123456789"))
        c.clear();self.assertEqual(len(c),0)
    def test_key_separates_sources_and_crop(self):
        a=preview_cache.key(("a",1,2,"sha"),1,"crop",200,300,[0,.5])
        self.assertNotEqual(a,preview_cache.key(("a",1,3,"sha"),1,"crop",200,300,[0,.5]))
        self.assertNotEqual(a,preview_cache.key(("a",1,2,"sha"),1,"crop",200,300,[1,.5]))
        self.assertEqual(preview_cache.key(("a",),1,None,200,300,[0,.5]),preview_cache.key(("a",),1,None,200,300,[1,.5]))
    def test_concurrent_bound(self):
        c=preview_cache.PreviewCache(100,10)
        def work(n):
            for i in range(100):c.put((n,i),b"a"*13);c.get((n,i))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(work,range(4)))
        self.assertLessEqual(c.size,100);self.assertLessEqual(len(c),10)
class QueuePolicy(unittest.TestCase):
    def test_manual_review_hold_only_in_studio(self):
        base=dict(worker=False,active_job=False,paused=False,modal=False,protect=True,manual_review=True,studio_visible=True)
        self.assertFalse(queuepolicy.can_dispatch(**base))
        self.assertTrue(queuepolicy.can_dispatch(**{**base,"studio_visible":False}))
        self.assertTrue(queuepolicy.can_dispatch(**{**base,"manual_review":False}))
        self.assertTrue(queuepolicy.can_dispatch(**{**base,"protect":False}))
        for key in ("worker","active_job","paused","modal"):
            self.assertFalse(queuepolicy.can_dispatch(**{**base,"studio_visible":False,key:True}))
