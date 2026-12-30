import os, shutil, tempfile, unittest, sqlite3
from pathlib import Path
from unittest.mock import patch
from pulseclip import catalog, core, storage, jobs, theme

class ThemeGeometry(unittest.TestCase):
    def test_rounding(self):
        for r in (3,9,10):
            spans=list(theme.rounded_spans(25,r))
            self.assertEqual(len(spans),25)
            self.assertEqual(spans,spans[::-1])
            self.assertGreater(spans[0][0],0)
            self.assertEqual(spans[12],(0,25))
            for a,b in spans:self.assertEqual(a+b,25)
        with self.assertRaises(ValueError):list(theme.rounded_spans(5,9))

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class ExportCatalog(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.root=Path(td.name)
        p=patch.object(storage,'ROOT',self.root/'state');p.start();self.addCleanup(p.stop)
        self.source=self.root/'Матч №1.mkv'
        core.run(core.ffmpeg('-f','lavfi','-i','testsrc2=size=320x180:rate=30:duration=2','-c:v','libx264',self.source))
        self.media=core.probe(self.source);self.clip=core.Clip(0,1,73,[])
        self.target=self.root/'Ролик.mp4'
    def export(self):
        return core.export(self.media,0,1,self.target,'fit',None,False,resolution='720',fps=30,quality='fast')
    def test_real_file_and_status(self):
        # Earlier DB with history remains intact.
        storage.remember(self.media.path,[self.clip])
        encoder=self.export()
        self.assertTrue(catalog.register(self.target,self.source,'clip',encoder,self.clip))
        row=catalog.rows('матч')[0]
        self.assertEqual((row['width'],row['height'],round(row['fps']),row['score']),(720,1280,30,73))
        self.assertEqual(row['encoder'],'libx264');self.assertEqual(row['status'],'present')
        catalog.record(self.target,self.source,'clip',encoder,self.clip)
        self.assertEqual(len(catalog.rows()),1);self.assertEqual(row['created'],catalog.rows()[0]['created'])
        self.assertEqual(storage.stored(self.media.path)[0].score,73)
        with self.target.open('ab') as f:f.write(b'external change')
        self.assertEqual(catalog.rows(status='changed')[0]['path'],str(self.target))
        self.assertEqual(catalog.rows(status='present'),[])
        self.target.unlink()
        self.assertEqual(catalog.rows(status='missing')[0]['path'],str(self.target))
    def test_queue_recovery_and_montage(self):
        self.assertTrue(storage.enqueue(self.media.path,True));self.assertTrue(storage.claim(self.media.path))
        p=jobs.create_plan(self.media,[self.clip],self.root/'out','fit',None,False,{'resolution':'720','fps':30,'quality':'fast'},False)
        storage.store_plan(self.media.path,p)
        files=jobs.run(self.media,p)
        self.assertEqual(catalog.rows()[0]['kind'],'queue')
        with patch.object(core,'export',side_effect=AssertionError('must not encode again')):
            self.assertEqual(jobs.run(self.media,p),files)
        self.assertEqual(len(catalog.rows()),1)
        result=core.export_montage(self.media,[self.clip,core.Clip(1,2,60,[])],self.target,'fit',None,False,resolution='720',fps=30,quality='fast')
        self.assertTrue(catalog.register(result,self.source,'montage'))
        row=catalog.rows()[0];self.assertEqual(row['kind'],'montage');self.assertIsNone(row['score']);self.assertAlmostEqual(row['duration'],2,delta=.2)
    def test_saved_hint_enters_real_analysis(self):
        from pulseclip import bookmarks
        bookmarks.save(self.media.path,self.media.duration,[{"time":.8,"label":"Мой тестовый момент"}],bookmarks.signature(self.media.path))
        hints=bookmarks.get(self.media.path,self.media.duration)
        clips=core.analyze(self.media,None,None,2,1,markers=hints,ranker="smart")
        self.assertTrue(any("Мой тестовый момент" in " ".join(c.reasons) for c in clips))
    def test_failed_registration_does_not_remove_file(self):
        self.export();logs=[]
        with patch.object(catalog,'record',side_effect=sqlite3.OperationalError('database locked')):
            self.assertFalse(catalog.register(self.target,self.source,'clip',log=logs.append))
        self.assertTrue(self.target.exists());self.assertTrue(logs)
        self.assertFalse(catalog.register(self.root/'not_published.mp4',self.source,'clip',log=logs.append))
        self.assertEqual(catalog.rows(),[])

class BookmarkTests(unittest.TestCase):
    def test_persistence_dedup_and_replaced_source(self):
        from pulseclip import bookmarks
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)/'state'):
            path=Path(d)/'recording.mkv';path.write_bytes(b'old')
            sig=bookmarks.signature(path)
            hints=[{'time':3.5,'label':'  Драка   в миде '},{'time':3.5,'label':'Драка в миде'}, {'time':9.2,'label':'Убийство','source':'replay','weight':.8}]
            saved=bookmarks.save(path,12,hints,sig)
            self.assertEqual(len(saved),2);self.assertEqual(saved,bookmarks.get(path,12))
            self.assertEqual(saved[1]['weight'],.8)
            bookmarks.save(path,12,saved[:1],sig);self.assertEqual(len(bookmarks.get(path,12)),1)
            path.write_bytes(b'new recording')
            self.assertEqual(bookmarks.get(path,12),[])
            with self.assertRaises(ValueError):bookmarks.save(path,12,saved,sig)
    def test_invalid_values_rejected(self):
        from pulseclip import bookmarks
        for t in (float('nan'),float('inf'),-1,12):
            with self.assertRaises(ValueError):bookmarks.normalize([{'time':t}],12)
        with self.assertRaises(ValueError):bookmarks.normalize([{'time':2,'weight':3}],12)
