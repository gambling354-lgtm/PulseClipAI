import json,tempfile,shutil,unittest,os,sys,subprocess
from pathlib import Path
from unittest.mock import patch
from pulseclip import projects,storage,core,source_tracks,bookmarks

class ProjectValidation(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name);self.p=self.d/"source.mkv";self.p.write_bytes(b"0123456789"*50000)
        self.m=core.Media(str(self.p),30,320,180,[{},{}],60)
        self.clip=core.Clip(2,8,90,["test"],segments=[{"start":3,"end":4,"text":"caption"}],favorite=True,rating=1,title="Title",title_edited=True)
        self.data=projects.build(self.m,[self.clip],[{"time":4,"label":"marker"}],{"game":0,"mic":1,"audio":None})
    def test_portable_and_validation(self):
        p=projects.save(self.d/"project.pulseclip.json",self.data)
        self.assertNotIn(str(self.d),p.read_text())
        r=projects.read(p);self.assertEqual(r["clips"],[self.clip]);self.assertIsNone(r["roles"]["audio"])
        with self.assertRaises(ValueError):projects.save(p,self.data)
        self.data["clips"][0]["start"]=-1
        with self.assertRaises(ValueError):projects.validate(self.data)
    def test_middle_content_change(self):
        q=self.d/"renamed.mkv";shutil.copyfile(self.p,q)
        self.assertEqual(projects.identity(q),projects.identity(self.p))
        with q.open("r+b") as f:f.seek(250000);f.write(b"changed")
        self.assertNotEqual(projects.identity(q),projects.identity(self.p))
        with self.assertRaises(ValueError):projects.match(projects.validate(self.data),q)
    def test_bad_json_and_source_paths(self):
        self.data["source"]["name"]="../other.mkv"
        with self.assertRaises(ValueError):projects.validate(self.data)
        p=self.d/"bad.json";p.write_text("{bad")
        with self.assertRaises(ValueError):projects.read(p)
    def test_bad_clip_types(self):
        self.data["clips"][0]["rating"]="1"
        with self.assertRaises(ValueError):projects.validate(self.data)

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class Restore(unittest.TestCase):
    def test_moved_project_merge_and_cli(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            root=Path(d);src=root/"source.mkv";moved=root/"renamed.mkv"
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=5","-f","lavfi","-i","sine=frequency=440:duration=5","-c:v","libx264","-preset","ultrafast","-c:a","aac",src))
            m=core.probe(src);c=core.Clip(1,3,80,["original"],title="Edited title",title_edited=True,segments=[{"start":1.5,"end":2,"text":"edited"}],captions_edited=True,rating=1)
            p=projects.save(root/"edit.pulseclip.json",projects.build(m,[c],[{"time":2,"label":"important"}],{"game":0,"mic":None,"audio":0}))
            src.rename(moved);project=projects.read(p)
            existing=core.Clip(3,4,10,["existing"]);storage.remember(str(moved),[existing])
            mm,n=projects.restore(project,moved)
            self.assertEqual(n,1);self.assertEqual(storage.stored(str(moved)),[existing,c])
            self.assertEqual(bookmarks.get(moved,mm.duration)[0]["label"],"important")
            self.assertEqual(source_tracks.get(moved,1),{"game":0,"mic":None,"audio":0})
            self.assertEqual(projects.restore(project,moved)[1],0)
            source_tracks.save(mm,{"game":None,"mic":0,"audio":None})
            projects.restore(project,moved);self.assertIsNone(source_tracks.get(moved,1)["audio"])
            env=dict(os.environ,LOCALAPPDATA=str(root/"cli"))
            proc=subprocess.run([sys.executable,"-m","pulseclip",str(moved),"--restore-project",str(p)],env=env,capture_output=True,text=True,encoding="utf-8")
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["imported_clips"],1)
            self.assertTrue((root/"cli"/"PulseClipAI"/"history.sqlite3").exists())
