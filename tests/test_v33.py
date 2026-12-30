import os, tempfile, unittest, zipfile, json, hashlib, struct, base64, threading
from pathlib import Path
from unittest.mock import patch
from dataclasses import asdict
import numpy as np
from pulseclip import core,studio_pro,health_hud,studio_waveform,studio_worker,studio_prefs,update_bundle,storage,playerkills,framing
from pulseclip.cache import fingerprint
from pulseclip.review import UndoStack

class ModelTests(unittest.TestCase):
    def test_split_preserves_local_kill_counts_and_caption_timing(self):
        c=core.Clip(10,30,99,["KDA"],anchor=12,score_details={"player_kills":3,"times":[12,24],"event_counts":[2,1]},segments=[{"start":13,"end":23,"text":"до после","words":[{"start":13,"end":14,"word":"до "},{"start":22,"end":23,"word":"после"}]}])
        a,b=studio_pro.split_clip(c,20)
        self.assertEqual((a.start,a.end,b.start,b.end),(10,20,20,30))
        self.assertEqual((a.score_details["player_kills"],b.score_details["player_kills"]),(2,1))
        self.assertEqual((a.transcript,b.transcript),("до","после"))
    def test_legacy_ambiguous_split_does_not_invent_counts(self):
        c=core.Clip(0,20,90,[],score_details={"player_kills":3,"times":[2,15]})
        a,b=studio_pro.split_clip(c,10)
        self.assertEqual(a.score_details["player_kills"]+b.score_details["player_kills"],0)
    def test_merge_and_disallow_gap(self):
        a=core.Clip(1,5,90,[],score_details={"player_kills":1,"times":[4]})
        b=core.Clip(4,8,90,[],score_details={"player_kills":1,"times":[4]})
        m=studio_pro.merge_touching([a,b])
        self.assertEqual((m.start,m.end,m.score_details["times"]),(1,8,[4.]))
        self.assertEqual(m.score_details["player_kills"],1)
        with self.assertRaises(ValueError):studio_pro.merge_touching([a,core.Clip(8,10,50,[])])
    def test_caption_validation(self):
        rows=studio_pro.validate_caption_rows([(0,2,"привет"),(2,3,"мир")],100,105)
        self.assertEqual(rows[1],{"start":102.,"end":103.,"text":"мир"})
        with self.assertRaises(ValueError):studio_pro.validate_caption_rows([(0,3,"a"),(2,4,"b")],100,105)
        with self.assertRaises(ValueError):studio_pro.validate_caption_rows([(0,float("nan"),"a")],100,105)
    def test_rating_changes_candidates_not_exact_kills(self):
        rows=[core.Clip(i*10,i*10+5,70,[],rating=1,score_details={"voice_reaction":True,"voice_role":"Микрофон"}) for i in range(5)]
        counts=studio_pro.profile([("source",rows)])
        self.assertEqual(counts,{"voice_mic":(5,0)})
        c=core.Clip(0,4,50,[],score_details={"voice_reaction":True,"voice_role":"Микрофон"})
        kill=core.Clip(0,4,98,[],score_details={"player_kills":3})
        studio_pro.personalize([c,kill],counts)
        self.assertGreater(c.score,50);self.assertLessEqual(c.score,62);self.assertEqual(kill.score,98)
        studio_pro.tag_multikills([kill]);self.assertTrue(kill.score_details["kill_group"])
    def test_undo_redo_snapshots(self):
        u=UndoStack();a=[core.Clip(0,2,0,[])];b=[core.Clip(0,3,0,[])]
        u.push(a);a[0].end=1
        self.assertEqual(u.undo(b)[0].end,2);self.assertEqual(u.redo(u.items[-1] if u.items else [core.Clip(0,2,0,[])])[0].end,3)
    def test_hp_fraction_and_recovery(self):
        def bar(ratio):
            arr=np.zeros((health_hud.HEIGHT,health_hud.WIDTH,3),dtype=np.uint8)
            arr[:,:int(health_hud.WIDTH*ratio)]=[55,175,40]
            return health_hud.fraction(arr.tobytes())
        self.assertAlmostEqual(bar(.15),.15,places=2)
        self.assertIsNone(bar(0))
        values=[bar(x) for x in [.9]*6+[.55,.3]+[.15]*4+[.25,.4,.5,.5,.5]+[.75]*15]
        hits=health_hud.recoveries(values,len(values))
        self.assertEqual(len(hits),1);self.assertTrue(hits[0].score_details["hp_recovery"])
        values[11]=None;self.assertEqual(health_hud.recoveries(values,len(values)),[])
    def test_settings(self):
        cfg=studio_prefs.validate({"mode":"smart","layout":"follow","caption_style":"pulse","caption_position":"middle","personalize":False,"srt":True})
        self.assertEqual((cfg["mode"],cfg["layout"],cfg["caption_style"],cfg["caption_position"],cfg["personalize"],cfg["srt"]),("smart","follow","pulse","middle",False,True))

class UpdateTests(unittest.TestCase):
    def bundle(self,p,*,bad_hash=False,evil=False,ver="0.34.0"):
        files={"Install_or_Update.bat":b"echo test","pulseclip/__init__.py":b"test","installer/setup_worker.ps1":b"test"}
        manifest={"product":"PulseClip AI","version":ver,"files":{k:hashlib.sha256(v).hexdigest() for k,v in files.items()}}
        if bad_hash:manifest["files"]["Install_or_Update.bat"]="0"*64
        with zipfile.ZipFile(p,"w") as z:
            for k,v in files.items():z.writestr("PulseClipAI/"+k,v)
            z.writestr("PulseClipAI/release_manifest.json",json.dumps(manifest))
            if evil:z.writestr("PulseClipAI/../evil",b"x")
    def test_stages_valid_newer(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"PulseClipAI_v0.34_Windows.zip";self.bundle(p)
            self.assertEqual(update_bundle.discover(d,"0.33.0")[2],"0.34.0")
            result=update_bundle.stage(p,"0.33.0",Path(d)/"staging")
            self.assertEqual(Path(result["installer"]).read_bytes(),b"echo test")
    def test_remote_channel_download_integrity(self):
        import io
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"release.zip";self.bundle(p);raw=p.read_bytes()
            feed="https://updates.example.test/feed.json"
            meta={"product":"PulseClip AI","version":"0.34.0","archive":"release.zip","sha256":hashlib.sha256(raw).hexdigest(),"size":len(raw)}
            def opener(url,origin_url):return io.BytesIO(json.dumps(meta).encode() if url==feed else raw)
            result=update_bundle.remote_stage(feed,"0.33.0",Path(d)/"staging",opener=opener)
            self.assertTrue(Path(result["installer"]).is_file())
            meta["sha256"]="0"*64
            with self.assertRaises(ValueError):update_bundle.remote_stage(feed,"0.33.0",Path(d)/"staging",opener=opener)
            meta["archive"]="https://evil.example.test/release.zip"
            with self.assertRaises(ValueError):update_bundle.remote_check(feed,"0.33.0",opener)
    def test_tampering_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x.zip";self.bundle(p,bad_hash=True)
            out=Path(d)/"out"
            with self.assertRaises(ValueError):update_bundle.stage(p,"0.33.0",out)
            self.assertEqual(list(out.iterdir()),[])
            self.bundle(p,evil=True)
            with self.assertRaises(ValueError):update_bundle.inspect(p,"0.33.0")
            self.bundle(p,ver="0.32.0")
            with self.assertRaises(ValueError):update_bundle.inspect(p,"0.33.0")

class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name);cls.path=cls.root/"synthetic.mkv"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","testsrc2=size=320x180:rate=15:duration=8","-f","lavfi","-i","sine=frequency=200:duration=8","-f","lavfi","-i","sine=frequency=500:duration=8","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-threads","2","-c:a","pcm_s16le",cls.path),None)
        cls.media=core.probe(cls.path)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def run_job(self,kind,**extra):
        with patch.object(storage,"ROOT",self.root/"userdata"):
            return studio_worker.execute({"kind":kind,"media":asdict(self.media),"identity":fingerprint(self.path),**extra},threading.Event(),lambda *x:None,lambda x:None)
    def test_real_audio_waveforms(self):
        r=self.run_job("waveform",game=0,mic=1)
        self.assertEqual(set(r["tracks"]),{"0","1"})
        self.assertTrue(all(38<=len(x)<=42 and max(x)>.05 for x in r["tracks"].values()))
    def test_real_vertical_frame(self):
        c=core.Clip(1,3,90,[],framing=framing.settings("crop",(.2,.5)))
        raw=base64.b64decode(self.run_job("vertical_preview",clip=asdict(c),time=2,layout="fit"))
        self.assertEqual(raw[:8],b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II",raw[16:24]),(360,640))
    def test_caption_worker_offsets_mock_model(self):
        c=core.Clip(3,5,80,[])
        with patch.object(core,"speech_segments",return_value=[{"start":.2,"end":1.1,"text":"тест","words":[{"start":.2,"end":1.1,"word":"тест"}]}]) as model:
            r=self.run_job("caption_generate",clip=asdict(c),track=1,model="tiny",device="cpu")
            self.assertEqual(r[0]["start"],3.2);self.assertEqual(r[0]["end"],4.1)
            self.assertEqual(model.call_args.args[0].duration,2)
    def test_smart_preserves_all_confirmed_kills_when_optional_detectors_fail(self):
        kill=playerkills.Kill(time=3,count=2,uncertainty=0)
        with patch.object(playerkills,"preflight",return_value={"note":"ok","ok":True,"gpu":False}),patch.object(playerkills,"scan",return_value=([kill],{"frames":8,"readable":8,"resets":0})),patch("pulseclip.voice_reactions.analyze",side_effect=core.MediaError("audio failed")),patch.object(core,"analyze",side_effect=core.MediaError("motion failed")),patch.object(health_hud,"scan",side_effect=core.MediaError("hp failed")):
            r=self.run_job("analyze",mode="smart",roi=[.03,.05,.08,.02],game=0,mic=1,prefs={"personalize":False},cache=False)
        self.assertEqual(sum(c["score_details"].get("player_kills",0) for c in r["clips"]),2)
        self.assertIn("motion failed",r["note"])
    def test_real_hp_video_scan(self):
        p=self.root/"hp_test.mkv"
        # Use flat synthetic HUD region; no Dota artwork or source gameplay.
        filters="drawbox=x=110:y=170:w=90:h=4:c=0x38b028:t=fill:enable='between(t,0,5)+between(t,20,31)',drawbox=x=110:y=170:w=50:h=4:c=0x38b028:t=fill:enable='between(t,5,7)',drawbox=x=110:y=170:w=14:h=4:c=0x38b028:t=fill:enable='between(t,8,12)',drawbox=x=110:y=170:w=26:h=4:c=0x38b028:t=fill:enable='between(t,13,14)',drawbox=x=110:y=170:w=47:h=4:c=0x38b028:t=fill:enable='between(t,15,19)'"
        core.run(core.ffmpeg("-y","-f","lavfi","-i","color=size=320x180:rate=2:duration=32","-vf",filters,"-c:v","libx264","-threads","2",p),None)
        m=core.probe(p);hits=health_hud.scan(m,None,lambda p:None,lambda s:None)
        self.assertTrue(hits)
    def test_cross_match_collection_plan_and_real_render(self):
        import shutil
        second=self.root/"second.mkv";shutil.copy2(self.path,second)
        c=core.Clip(0,1.1,90,[],favorite=True,framing=framing.settings("crop"))
        with patch.object(storage,"ROOT",self.root/"userdata_cross"):
            storage.remember(str(self.path.resolve()),[c]);storage.remember(str(second.resolve()),[c])
            call=lambda kind,**extra:studio_worker.execute({"kind":kind,**extra},threading.Event(),lambda *args:None,lambda s:None)
            data=call("compilation_collect",paths=[str(self.path),str(second)])
            self.assertEqual(len(data["items"]),2)
            plan=call("compilation_plan",items=data["items"],budget=30,order="hook")
            self.assertEqual(len(plan["selected"]),2)
            dest=self.root/"cross_match.mp4"
            result=call("compilation_render",items=[data["items"][i] for i in plan["selected"]],dest=str(dest),nvenc=False,quality="fast",layout="crop")
            m=core.probe(dest);self.assertEqual((m.width,m.height,round(m.fps),len(m.audio)),(1080,1920,60,1));self.assertEqual(len(result["parts"]),2)
    def test_real_export_and_montage(self):
        a=core.Clip(0,1.3,90,[],segments=[{"start":.1,"end":1.1,"text":"Тест субтитров"}],framing=framing.settings("crop",(.25,.5)))
        b=core.Clip(4,5.2,90,[],segments=[{"start":4.1,"end":4.9,"text":"Вторая часть"}],framing=framing.settings("follow"))
        opts=dict(folder=str(self.root/"out"),layout="fit",nvenc=False,game=0,mic=1,subtitles=True,quality="fast",prefs={"srt":True,"caption_style":"pulse"})
        result=self.run_job("export",clips=[asdict(a)],**opts)
        path=Path(result[0]["path"]);m=core.probe(path);self.assertEqual((m.width,m.height,round(m.fps),len(m.audio)),(1080,1920,60,1))
        self.assertTrue(path.with_suffix(".srt").exists())
        dest=self.root/"montage.mp4"
        result=self.run_job("montage",clips=[asdict(a),asdict(b)],dest=str(dest),**opts)
        m=core.probe(dest);self.assertEqual((m.width,m.height,round(m.fps),len(m.audio)),(1080,1920,60,1))
        self.assertLess(abs(m.duration-2.5),.25);self.assertTrue(dest.with_suffix(".srt").exists())

if __name__=="__main__":unittest.main()
