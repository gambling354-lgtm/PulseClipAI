import array, math, tempfile, unittest, wave, threading
from pathlib import Path
from unittest.mock import patch
from pulseclip import core, review, storage, soundmatch

def signal(seconds=1):
    return [int(12000*math.sin(2*math.pi*(200+400*(i//1024))*i/4096)) for i in range(int(seconds*4096))]
def save_wav(path, samples):
    with wave.open(str(path),"wb") as w:
        w.setparams((1,2,4096,0,"NONE","not compressed"))
        w.writeframes(array.array("h",samples).tobytes())

class SoundTests(unittest.TestCase):
    def test_fft_fallback(self):
        samples=signal()[:256]
        expected=soundmatch.fingerprint(samples)
        with patch.object(soundmatch,"_np",None):
            actual=soundmatch.fingerprint(samples)
        self.assertEqual(expected,actual)
        self.assertEqual(soundmatch.fingerprint([0]*256),[0.]*12)
    def test_scaled_signal_and_rejection(self):
        raw=signal()
        ref=[soundmatch.fingerprint(raw[i:i+256]) for i in range(0,len(raw),256)]
        source=[[0.]*12]*48+ref+[[0.]*12]*48
        self.assertEqual(soundmatch.match_frames(source,ref),[(3.5,1.0)])
        self.assertEqual(soundmatch.match_frames([[0.]*12]*100,ref),[])
    def test_cancel_matching(self):
        stop=threading.Event();stop.set()
        ref=[[1.]+[0.]*11]*16
        with self.assertRaises(core.Cancelled):soundmatch.match_frames(ref*6,ref,stop=stop)
    def test_actual_ffmpeg_reference(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/"examples";folder.mkdir()
            ref=signal();save_wav(folder/"reaction.wav",ref)
            src=root/"source.wav";save_wav(src,[0]*(3*4096)+[v//3 for v in ref]+[0]*(4*4096))
            video=root/"source.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=8","-i",str(src),"-c:v","libx264","-c:a","pcm_s16le","-shortest",str(video)))
            m=core.probe(str(video));hits=soundmatch.search(m,0,folder)
            self.assertTrue(any(3.2<h["time"]<3.8 for h in hits),hits)
            trace={}
            clips=core.analyze(m,0,None,count=3,length=2,sound_folder=folder,trace=trace.update)
            self.assertTrue(any(c.category=="Звуковое совпадение" for c in clips),clips)
            self.assertEqual(set(trace),{"game","mic","motion","killfeed"})
            self.assertGreater(len(trace["game"]),0)

class ReviewTests(unittest.TestCase):
    def test_filters_and_order(self):
        a=core.Clip(0,2,10,[],favorite=True,rating=-1)
        b=core.Clip(3,5,50,[],rating=1)
        self.assertEqual([i for i,c in review.visible([a,b])],[1,0])
        self.assertEqual([i for i,c in review.visible([a,b],"Отклонённые")],[0])
        self.assertEqual(storage.eligible([a,b]),[b])
        self.assertEqual(storage.eligible([a,b],True,False),[a])
    def test_envelope_spike(self):
        samples=[0]*1000;samples[503]=1
        self.assertEqual(max(v for x,v in review.envelope(samples,20)),1)
        self.assertEqual(len(review.envelope(samples,20)),20)
    def test_undo_snapshot(self):
        a=core.Clip(0,2,10,[]);u=review.UndoStack(2)
        u.push([a]);a.start=1
        self.assertEqual(u.undo()[0].start,0)
        self.assertIsNone(u.undo())
    def test_preserve_manual_and_bounds(self):
        old=core.Clip(1,6,30,[],bounds_edited=True,favorite=True,rating=-1)
        manual=core.Clip(12,14,0,["Добавлено вручную"])
        new=core.Clip(2,7,90,[])
        result=storage.preserve_edits([new],[old,manual])
        self.assertEqual((result[0].start,result[0].end,result[0].rating),(1,6,-1))
        self.assertTrue(result[1].manual)
        self.assertEqual(len(result),2)
    def test_trace_invalidation(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            p=Path(d)/"source.mkv";p.write_bytes(b"a")
            storage.remember_trace(str(p),{"game":[.5]})
            self.assertEqual(storage.stored_trace(str(p)),{"game":[.5]})
            p.write_bytes(b"bb")
            self.assertEqual(storage.stored_trace(str(p)),{})
    def test_actual_720_export(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"in.mkv";dest=Path(d)/"out.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-c:v","libx264",str(p)))
            m=core.probe(str(p))
            core.export(m,0,1,dest,audio_track=None,nvenc=False,fps=60,quality="fast",resolution="720",fade=True,subtitles=True,segments=[{"start":0,"end":.9,"text":"Проверка"}])
            n=core.probe(str(dest));self.assertEqual((n.width,n.height),(720,1280))
            self.assertAlmostEqual(n.duration,1,delta=.1)

if __name__=="__main__":unittest.main()
