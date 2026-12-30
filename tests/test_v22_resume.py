import json,tempfile,threading,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,reelpack,compilation,catalog,storage
from pulseclip.cache import fingerprint

class Resume(unittest.TestCase):
    def fixture(self,root):
        src=root/"s.mkv";src.write_bytes(b"synthetic")
        items=[compilation.Item(str(src),tuple(fingerprint(src)),core.Clip(i,i+1,80,[])) for i in (0,2)]
        return items,reelpack.plan(items,1.5,2)
    def test_completed_not_reencoded(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);items,plan=self.fixture(root);out=root/"pack";stop=threading.Event()
            def fake(chosen,dest,*args,**kw):
                Path(dest).write_bytes(b"part"+Path(dest).name.encode());stop.set()
                return {"path":str(dest),"duration":1.02,"encoder":"libx264"}
            with patch.object(compilation,"render",side_effect=fake),patch.object(catalog,"register"):
                with self.assertRaises(core.Cancelled):reelpack.render(items,plan,out,stop=stop)
            before=(out/"reel_01.mp4").read_bytes()
            def second(chosen,dest,*args,**kw):
                self.assertEqual(Path(dest).name,"reel_02.mp4")
                Path(dest).write_bytes(b"second");return {"path":str(dest),"duration":1.02,"encoder":"libx264"}
            with patch.object(compilation,"render",side_effect=second) as render,patch.object(catalog,"register"):
                result=reelpack.resume(out);self.assertEqual(render.call_count,1)
            self.assertEqual(result["manifest"]["status"],"done")
            self.assertEqual((out/"reel_01.mp4").read_bytes(),before)
            (out/"reel_01.mp4").write_bytes(b"tampered")
            with self.assertRaises(ValueError):reelpack.resume(out)
    def test_unreceipted_file_never_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);items,plan=self.fixture(root);out=root/"pack"
            with patch.object(compilation,"render",side_effect=core.MediaError("failure")):
                with self.assertRaises(core.MediaError):reelpack.render(items,plan,out)
            p=out/"reel_01.mp4";p.write_bytes(b"unknown")
            with self.assertRaises(ValueError):reelpack.resume(out)
            self.assertEqual(p.read_bytes(),b"unknown")
