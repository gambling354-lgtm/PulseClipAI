import os, struct, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import playerkills, core, hudlocator, studio_prefs, studio_selection, storage, studio_worker
from pulseclip.cache import fingerprint
from pulseclip.studio_process import worker_command, Job

class TestCounter(unittest.TestCase):
    def test_double_kill_same_interval(self):
        track=playerkills.KdaTracker()
        for i,v in enumerate([(0,0,0)]*2+[(2,0,1)]*2+[(2,0,2)]*2):track.observe(i,v)
        self.assertEqual([(e.time,e.count) for e in track.events],[(2,2)])
    def test_triple_requires_third_read(self):
        track=playerkills.KdaTracker()
        for i,v in enumerate([(1,0,0)]*2+[(4,0,0)]*2+[(1,0,0)]*2+[(4,0,0)]*3):track.observe(i,v)
        self.assertEqual([(e.time,e.count) for e in track.events],[(6,3)])
    def test_unique_offset_and_ambiguous_offsets(self):
        a=[12,51,127,231,450,630];b=[playerkills.Kill(x+72) for x in [12,127,231,450,630]]
        self.assertEqual(playerkills.align_offset(a,b)["offset"],72)
        self.assertIsNone(playerkills.align_offset([10,20,30,40,50],[playerkills.Kill(x) for x in [110,120,130]]))
    def test_no_kills_when_deaths_and_assists_change(self):
        t=playerkills.KdaTracker()
        for i,v in enumerate([(3,0,0)]*3+[(3,1,1)]*5+[(3,4,8)]*5):t.observe(i,v)
        self.assertEqual(t.events,[])
    @unittest.skipUnless(hudlocator.available(),"NumPy optional")
    def test_component_boxes(self):
        import numpy as np
        a=np.zeros((80,200),dtype=bool)
        a[5:15,10:14]=True;a[8:13,13:18]=True;a[25:30,40:47]=True
        self.assertEqual(sorted(hudlocator.components(a)),[[10,5,18,15,60],[40,25,47,30,35]])
    @unittest.skipUnless(hudlocator.available(),"NumPy optional")
    def test_split_rejects_non_slash_components(self):
        import numpy as np
        a=np.zeros((80,200),dtype=np.uint8)
        a[20:60,10:40]=255;a[20:60,70:100]=255;a[20:60,130:160]=255
        data=b"P5\n200 80\n255\n"+a.tobytes()
        self.assertIsNone(hudlocator.split_digits(data))
    @unittest.skipUnless(hudlocator.available(),"NumPy optional")
    def test_group_localization(self):
        import numpy as np
        a=np.zeros((180,500),dtype=np.uint8)
        # Five isolated text-like glyphs with vertical holes, on dark patch.
        for x in range(330,430,19):
            a[40:65,x:x+12]=245;a[45:60,x+3:x+9]=0
        boxes=hudlocator.candidate_boxes(a)
        self.assertTrue(any(l<=330 and r>=418 and t<=40 and b>=65 for _,(l,t,r,b) in boxes),boxes)

class TestSettingsAndSelection(unittest.TestCase):
    def test_settings_validate_and_write(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            clean=studio_prefs.validate({"step":.5,"before":30,"mode":"match","roi_profiles":{"1920x1080":[.8,.05,.1,.07],"bad":[0,0,1,1]},"extra_limit":999})
            self.assertEqual(clean["mode"],"ocr");self.assertEqual(clean["extra_limit"],8)
            self.assertNotIn("bad",clean["roi_profiles"]);self.assertEqual(clean["step"],.5)
            studio_prefs.save(clean);self.assertEqual(studio_prefs.load(),clean)
    def test_hybrid_never_replaces_kill(self):
        exact=core.Clip(20,60,90,[],score_details={"player_kills":1})
        loud=core.Clip(100,140,99,[],signals=[0,1,0])
        overlap=core.Clip(30,55,100,[],signals=[1,0,1])
        fight=core.Clip(150,200,70,[],signals=[.8,0,.7])
        self.assertEqual(studio_selection.extras([exact],[loud,overlap,fight]),[exact,fight])
    def test_explicit_context_preferences(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)/'state'):
            p=Path(d)/'test.mkv';p.write_bytes(b'fake identity')
            m=core.Media(str(p),200,1920,1080,[])
            job={"kind":"analyze","mode":"match","media":m.__dict__,"identity":fingerprint(p),"match":{"players":[{"kills_log":[{"key":"npc_dota_hero_axe","time":100}]}]},"player":0,"offset":0,"prefs":{"before":30,"after":25}}
            result=studio_worker.execute(job,threading.Event(),lambda p,s:None,lambda s:None)
            self.assertEqual((result["clips"][0]["start"],result["clips"][0]["end"]),(70,125))

class TestPackaging(unittest.TestCase):
    def test_launcher_pe_header_and_imports(self):
        p=Path(__file__).resolve().parents[1]/"PulseClipAI_Setup.exe"
        if not p.exists():self.skipTest("Experimental launcher not distributed after Windows rejection")
        data=p.read_bytes()
        self.assertEqual(data[:2],b"MZ");pe=struct.unpack_from("<I",data,0x3c)[0]
        self.assertEqual(data[pe:pe+4],b"PE\0\0")
        self.assertEqual(struct.unpack_from("<H",data,pe+4)[0],0x8664)
        self.assertEqual(struct.unpack_from("<H",data,pe+24)[0],0x20b)
        self.assertEqual(struct.unpack_from("<H",data,pe+24+68)[0],2)
        for token in (b"GetModuleFileNameW",b"ShellExecuteW",b"MessageBoxW",b"GetSystemDirectoryW"):
            self.assertIn(token,data)
        self.assertIn("installer\\setup_gui.ps1".encode("utf-16le"),data)
    def test_worker_command_and_ping(self):
        self.assertIn("pulseclip.studio_worker",worker_command())
        j=Job({"kind":"ping"})
        e=j.events.get(timeout=10)
        self.assertEqual(e,{"kind":"done","data":{"pong":True}})
        self.assertTrue(j.finished.wait(5))
        self.assertEqual(j.process.returncode,0)
    def test_runtime_paths_bom(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);tool=root/'ffmpeg.exe';tool.write_bytes(b'x')
            (root/'runtime_paths.json').write_text('{"ffmpeg":'+__import__("json").dumps(str(tool))+'}',encoding='utf-8-sig')
            with patch.object(core.sys,'executable',str(root/'PulseClipWorker.exe')):
                self.assertEqual(core.binary("ffmpeg"),str(tool))

if __name__=="__main__":unittest.main()
