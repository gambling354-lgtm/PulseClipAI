"""Release/update tests using synthetic PE headers only, not a Windows build."""
import hashlib,io,json,struct,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from pulseclip import __version__,core,studio_prefs,update_bundle as u
from make_binary_release import build,pe_x64
FEED="https://github.com/example/PulseClipAI/releases/latest/download/release_feed.json"

def fake_pe(path,arch=0x8664):
    # Minimal header fixture, deliberately NOT an executable.
    b=bytearray(128);b[:2]=b"MZ";struct.pack_into("<I",b,60,64);b[64:68]=b"PE\0\0";struct.pack_into("<H",b,68,arch);path.write_bytes(b)

class ReleaseTests(unittest.TestCase):
    def test_scoped_github_redirect(self):
        self.assertTrue(u.valid_redirect("https://github.com/example/PulseClipAI/releases/download/v0.35.0/release_feed.json",FEED))
        self.assertTrue(u.valid_redirect("https://release-assets.githubusercontent.com/github-production-release-asset/x?sig=example",FEED))
        self.assertFalse(u.valid_redirect("https://github.com/other/PulseClipAI/releases/download/v0.35.0/release_feed.json",FEED))
        self.assertFalse(u.valid_redirect("https://evil.example/x",FEED))
        self.assertFalse(u.valid_redirect("https://objects.githubusercontent.com/x","https://updates.example/feed.json"))
    def test_prebuilt_package_roundtrip_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);dist=root/"dist";dist.mkdir();(dist/"_internal").mkdir()
            (dist/"_internal"/"fixture.bin").write_bytes(b"fixture")
            for n in ("PulseClipAI.exe","PulseClipWorker.exe"):fake_pe(dist/n)
            archive=build(dist,root/"stage",root/"release","example/PulseClipAI")
            data=json.loads((root/"release"/"release_feed.json").read_text())
            self.assertEqual(data["kind"],"windows-x64")
            m=u.inspect(archive,"0.34.0");self.assertEqual(m["version"],__version__)
            self.assertEqual(m["kind"],"windows-x64")
            raw=archive.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(),data["sha256"])
            def opener(url,origin):return io.BytesIO(json.dumps(data).encode() if url==FEED else raw)
            result=u.remote_stage(FEED,"0.34.0",root/"updates",opener=opener)
            self.assertTrue((Path(result["installer"]).parent/"app"/"PulseClipAI.exe").exists())
            self.assertEqual(result["kind"],"windows-x64")
            with self.assertRaises(ValueError):u.inspect(archive,__version__)
            stop=threading.Event();stop.set()
            with self.assertRaises(core.Cancelled):u.stage(archive,"0.34.0",root/"cancelled",stop)
            self.assertEqual(list((root/"cancelled").iterdir()),[])
    def test_other_repo_and_failed_hash_rejected(self):
        data={"product":"PulseClip AI","version":"0.36.0","kind":"windows-x64","archive":"https://github.com/evil/PulseClipAI/releases/latest/download/release.zip","size":10,"sha256":"0"*64}
        def opener(url,origin):return io.BytesIO(json.dumps(data).encode() if url==FEED else b"1234567890")
        with self.assertRaises(ValueError):u.remote_check(FEED,"0.35.0",opener)
        data["archive"]="release.zip"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):u.remote_stage(FEED,"0.35.0",d,opener=opener)
            self.assertEqual(list(Path(d).iterdir()),[])
    def test_reject_32bit_and_non_pe(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"exe";fake_pe(p,0x14c)
            with self.assertRaises(ValueError):pe_x64(p)
            p.write_bytes(b"Linux ELF")
            with self.assertRaises(ValueError):pe_x64(p)
    def test_disabled_update_and_source_default(self):
        self.assertFalse(studio_prefs.validate({"auto_updates":False})["auto_updates"])
        self.assertTrue(studio_prefs.validate({})["auto_updates"])
        self.assertEqual(u.installed_channel(),"")
    def test_binary_manifest_missing_worker(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"bad.zip";files={"Install_or_Update.bat":b"test","installer/setup_worker.ps1":b"test","installer/setup_gui.ps1":b"test","app/PulseClipAI.exe":b"test","app/release_channel.json":b"test"}
            with zipfile.ZipFile(p,"w") as z:
                for k,v in files.items():z.writestr("PulseClipAI/"+k,v)
                z.writestr("PulseClipAI/release_manifest.json",json.dumps({"product":"PulseClip AI","version":"0.35.0","kind":"windows-x64","files":{k:hashlib.sha256(v).hexdigest() for k,v in files.items()}}))
            with self.assertRaises(ValueError):u.inspect(p,"0.34.0")
if __name__=="__main__":unittest.main()
