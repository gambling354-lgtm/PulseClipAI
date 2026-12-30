import os, tempfile, unittest, shutil
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,events,source_tracks,storage,archive,compilation
from pulseclip.cache import fingerprint

class OCRTemporal(unittest.TestCase):
    def test_persistent_and_two_events(self):
        label=events.classify("Rampage")[0]
        samples=[{"time":i,"labels":[label] if i<=16 or i in (22,24,34) else []} for i in range(0,40,2)]
        hits,ignored=events.temporal_evidence(samples,gap=5)
        self.assertEqual(len(ignored),1);self.assertEqual(ignored[0]["time"],0)
        self.assertEqual([x["time"] for x in hits],[22,34])
    def test_duplicate_reads_and_gap(self):
        label=events.classify("Double kill")[0]
        samples=[{"time":3,"labels":[label]},{"time":3,"labels":[label]},{"time":4,"labels":[]},{"time":5,"labels":[]},{"time":6,"labels":[label]}]
        hits,ignored=events.temporal_evidence(samples)
        self.assertEqual([x["count"] for x in hits],[1,1]);self.assertEqual(ignored,[])
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("tesseract"),"FFmpeg + OCR required")
    def test_actual_video_persistent_and_transient(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"banner.mkv"
            # Original diagnostic text only: persistent word vs a later short event.
            filters="drawtext=text=RAMPAGE:fontcolor=white:fontsize=62:x=(w-tw)/2:y=35:enable='between(t,0,14.1)',drawtext=text=DOUBLE KILL:fontcolor=white:fontsize=55:x=(w-tw)/2:y=35:enable='between(t,20,22.1)'"
            core.run(core.ffmpeg("-f","lavfi","-i","color=c=black:s=640x360:r=30:d=26","-vf",filters,"-c:v","libx264","-preset","ultrafast",p))
            trace={};logs=[]
            with patch.object(core,"motion_levels",return_value=[0]*26):
                clips=core.analyze(core.probe(p),None,None,count=4,length=4,use_ocr=True,deep_ocr=True,ocr_region="banner",ocr_step=2,trace=trace.update,log=logs.append)
            self.assertEqual(len(trace["ocr_ignored"]),1,trace)
            self.assertEqual(len(trace["events"]),1,trace)
            self.assertEqual(len(clips),1);self.assertAlmostEqual(clips[0].anchor,20,delta=.1)
            self.assertTrue(any("Double Kill" in r for r in clips[0].reasons))
            self.assertTrue(logs)

class ArchiveTests(unittest.TestCase):
    def test_history_status_search_and_approved(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"Матч 1.mkv";q=Path(d)/"Матч 2.mkv";p.write_bytes(b"a");q.write_bytes(b"b")
            storage.remember(str(p),[core.Clip(0,1,80,[],rating=1,favorite=True)])
            storage.remember(str(q),[core.Clip(0,1,60,[])])
            self.assertEqual(len(archive.list_rows("матч")),2)
            self.assertEqual(archive.list_rows(only_approved=True)[0]["favorites"],1)
            p.write_bytes(b"changed");q.unlink()
            self.assertEqual(archive.list_rows(status="changed")[0]["path"],str(p))
            self.assertEqual(archive.list_rows(status="missing")[0]["path"],str(q))
    def test_saved_roles_preserve_explicit_none_and_identity(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"source.mkv";p.write_bytes(b"old")
            m=core.Media(str(p),3,320,180,[{},{}])
            sig=tuple(fingerprint(p));r={"game":1,"mic":None,"audio":None}
            source_tracks.save(m,r,sig);self.assertEqual(source_tracks.get(p,2),r)
            storage.remember(str(p),[core.Clip(0,1,80,[])])
            items,_=compilation.collect([p])
            self.assertTrue(items[0].explicit_roles);self.assertEqual(items[0].game,1);self.assertIsNone(items[0].audio)
            with self.assertRaises(ValueError):source_tracks.save(m,{"game":2,"mic":0,"audio":1})
            source_tracks.reset(m,sig);self.assertIsNone(source_tracks.get(p,2))
            source_tracks.save(m,r,sig)
            p.write_bytes(b"new")
            self.assertIsNone(source_tracks.get(p,2))
            with self.assertRaises(ValueError):source_tracks.save(m,r,sig)

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealTrackMemory(unittest.TestCase):
    def test_compilation_respects_saved_export_track(self):
        import array
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)/"state"):
            p=Path(d)/"source.mkv";out=Path(d)/"result.mp4"
            core.run(core.ffmpeg("-f","lavfi","-i","testsrc2=size=320x180:rate=30:duration=2",
                "-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=2",
                "-f","lavfi","-i","sine=frequency=880:sample_rate=48000:duration=2",
                "-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","aac",p))
            m=core.probe(p);source_tracks.save(m,{"game":0,"mic":1,"audio":1})
            storage.remember(m.path,[core.Clip(0,1.2,80,[])])
            items,_=compilation.collect([p])
            compilation.render(items,out,nvenc=False,mix=False,resolution="720",fps=30,quality="fast")
            raw=core.run(core.ffmpeg("-ss","0.2","-i",out,"-t","0.5","-vn","-ac","1","-ar","8000","-f","s16le","pipe:1"))
            data=array.array("h");data.frombytes(raw)
            crosses=sum(a<0<=b for a,b in zip(data,data[1:]))
            self.assertGreater(crosses,390);self.assertLess(crosses,490)
