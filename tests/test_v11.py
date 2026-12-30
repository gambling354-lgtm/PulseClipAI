import os, tempfile, threading, unittest, zipfile, shutil
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, jobs, storage, backup

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class QueueRecovery(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        p=patch.object(storage,"ROOT",self.root/"state");p.start();self.addCleanup(p.stop)
        self.src=self.root/"source.mp4"
        core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30","-t","3","-c:v","libx264","-pix_fmt","yuv420p",self.src),None)
        self.m=core.probe(self.src)
        self.assertTrue(storage.enqueue(self.m.path,True));self.assertTrue(storage.claim(self.m.path))
    def plan(self,n=2):
        clips=[core.Clip(i,i+1,80,[]) for i in range(n)]
        p=jobs.create_plan(self.m,clips,self.root/"out","fit",None,False,{"resolution":"720","fps":30,"quality":"fast","subtitles":False},True)
        storage.store_plan(self.m.path,p);return p
    def test_partial_restart_and_integrity(self):
        p=self.plan();original=core.export;calls=[]
        def interrupted(*a,**kw):
            calls.append(1)
            if len(calls)>1:raise core.MediaError("симуляция сбоя")
            return original(*a,**kw)
        with patch.object(core,"export",side_effect=interrupted):
            with self.assertRaises(core.MediaError):jobs.run(self.m,p)
        self.assertEqual(storage.queue_progress()[self.m.path],(1,2))
        first=Path(storage.receipt(self.m.path,p["id"],0)["target"])
        before=first.stat().st_mtime_ns;digest=jobs.hash_file(first)
        storage.recover_jobs();self.assertTrue(storage.claim(self.m.path))
        self.assertEqual(storage.get_plan(self.m.path),p)
        storage.save_settings(dict(storage.DEFAULTS,output=str(self.root/"wrong")))
        with patch.object(core,"export",wraps=original) as export:
            files=jobs.run(self.m,storage.get_plan(self.m.path))
            self.assertEqual(export.call_count,1)
        self.assertEqual(first.stat().st_mtime_ns,before);self.assertEqual(jobs.hash_file(first),digest)
        self.assertEqual(storage.queue_progress()[self.m.path],(2,2))
        self.assertEqual(len(files),2);self.assertTrue(all(Path(f).exists() for f in files))
        self.assertEqual(len(list((self.root/"out").glob("*report.json"))),1)
        with first.open("ab") as f:f.write(b"altered")
        with self.assertRaises(core.MediaError):jobs.run(self.m,p)
        self.assertTrue(first.read_bytes().endswith(b"altered"))
        first.unlink()
        with patch.object(core,"export",wraps=original) as export:
            jobs.run(self.m,p);self.assertEqual(export.call_count,1)
        storage.finish_job(self.m.path,"done")
        self.assertTrue(storage.enqueue(self.m.path,True));self.assertIsNone(storage.get_plan(self.m.path))
    def test_orphan_recovered_without_encoding(self):
        p=self.plan(1);out=Path(p["out"]);out.mkdir()
        target=out/f"source_auto_{p['id']}_001.mp4"
        core.export(self.m,0,1,target,"fit",None,False,**p["options"])
        with patch.object(core,"export",side_effect=AssertionError("duplicate export")):
            self.assertEqual(jobs.run(self.m,p),[str(target)])
        self.assertEqual(storage.receipt(self.m.path,p["id"],0)["encoder"],"recovered")
        storage.finish_job(self.m.path,"cancelled");self.assertTrue(storage.retry_job(self.m.path))
        self.assertEqual(storage.get_plan(self.m.path),p)
    def test_changed_source_and_cancel(self):
        p=self.plan(1);stat=self.src.stat()
        with self.src.open("r+b") as f:f.write(b"XXXX")
        os.utime(self.src,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.assertFalse(storage.enqueue(self.m.path,True))
        with self.assertRaises(core.MediaError):jobs.verify_source(self.m,p)
        stop=threading.Event();stop.set()
        with self.assertRaises(core.Cancelled):jobs.hash_file(self.src,stop)

class BackupTests(unittest.TestCase):
    def test_backup_integrity_and_corruption(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            root=Path(d);src=root/"local.mkv";src.write_bytes(b"fake")
            storage.remember(str(src),[core.Clip(0,1,80,[],transcript="локальная запись")])
            storage.enqueue(str(src),True)
            storage.save_settings(dict(storage.DEFAULTS,queue_paused=True))
            target=backup.create(root/"backup.zip")
            m=backup.verify(target);self.assertEqual(set(m["files"]),set(backup.FILES))
            self.assertEqual(storage.stored(str(src))[0].transcript,"локальная запись")
            self.assertTrue(storage.settings()["queue_paused"])
            with self.assertRaises(ValueError):backup.create(target)
            with zipfile.ZipFile(target) as srczip,zipfile.ZipFile(root/"broken.zip","w") as z:
                for n in srczip.namelist():z.writestr(n,b"{}" if n=="settings.json" else srczip.read(n))
            with self.assertRaises(ValueError):backup.verify(root/"broken.zip")
            with zipfile.ZipFile(root/"broken.zip","a") as z:z.writestr("../bad","oops")
            with self.assertRaises(ValueError):backup.verify(root/"broken.zip")
