import array,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,editing,framing,presets,storage,trackcheck

def amplitude(samples,rate,freq,start,end):
    a=int(rate*start);b=int(rate*end)
    values=samples[a:b];n=len(values)
    real=sum(v*math.cos(2*math.pi*freq*i/rate) for i,v in enumerate(values))
    imag=sum(v*math.sin(2*math.pi*freq*i/rate) for i,v in enumerate(values))
    return math.hypot(real,imag)*2/max(1,n)

def audio_samples(path,rate=8000):
    data=core.run(core.ffmpeg("-i",path,"-map","0:a:0","-ac","1","-ar",rate,"-f","s16le","pipe:1"))
    a=array.array("h");a.frombytes(data);return a

class FramingTests(unittest.TestCase):
    def test_validate_resolve_and_history(self):
        c=core.Clip(0,3,80,[],framing=framing.settings("dual",(0,1)),framing_edited=True)
        self.assertEqual(framing.resolve(c,"fit"),("dual",(0.,1.)))
        self.assertEqual(framing.resolve(core.Clip(0,3,4,[]),"fit"),("fit",None))
        for bad in ([2,0],[float("nan"),0],["1",0],[True,0],[]):
            with self.assertRaises(ValueError):framing.position(bad)
        found=storage.preserve_edits([core.Clip(0,3,90,[])],[c])
        self.assertEqual(framing.resolve(found[0],"fit"),("dual",(0.,1.)))
        self.assertTrue(found[0].framing_edited)
    def test_manual_follow_bypasses_tracking(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"out.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=1","-c:v","libx264",str(src)))
            m=core.probe(src)
            with patch.object(core,"focus_points",side_effect=AssertionError("manual mode should not track")):
                core.export(m,0,.8,out,layout="follow",position=(0,1),audio_track=None,nvenc=False,quality="fast",fps=30,resolution="720")
            self.assertEqual(core.probe(out).width,720)
    def test_real_pan_moves_visible_region(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"in.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=1","-vf","drawbox=x=0:y=0:w=112:h=180:color=white:t=fill","-c:v","libx264",str(src)))
            m=core.probe(src)
            def pixels(p):
                graph=core.filter_video("crop",30,position=p)+";[v]scale=54:96,format=gray[out]"
                return core.run(core.ffmpeg("-i",src,"-filter_complex_threads","2","-filter_complex",graph,"-map","[out]","-frames:v","1","-f","rawvideo","pipe:1"))
            left,right=pixels((0,.5)),pixels((1,.5))
            self.assertGreater(sum(left),sum(right)+500000)
            self.assertTrue(core.preview_png(m,.3,layout="dual",position=(1,.5)).startswith(b"\x89PNG"))
    def test_per_clip_montage_layout(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"out.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-c:v","libx264",str(src)))
            m=core.probe(src);clips=[core.Clip(0,.8,50,[],framing=framing.settings("crop",(0,.5))),core.Clip(1,1.8,50,[],framing=framing.settings("dual",(1,.5)))]
            original=core.export;calls=[]
            def wrap(*args,**kwargs):
                calls.append((args[4],kwargs["position"]));return original(*args,**kwargs)
            with patch.object(core,"export",side_effect=wrap):core.export_montage(m,clips,out,audio_track=None,nvenc=False,quality="fast",fps=30,resolution="720")
            self.assertEqual(calls,[("crop",(0.,.5)),("dual",(1.,.5))])
            self.assertAlmostEqual(core.probe(out).duration,1.6,delta=.1)

class AudioTests(unittest.TestCase):
    def test_profile_validation_and_nonmic(self):
        self.assertEqual(editing.single_audio_filter("duck",False,1),"")
        self.assertIn("highpass",editing.single_audio_filter("speech",True,1))
        self.assertIn("sidechaincompress",editing.audio_filter((0,1),.75,1,"duck"))
        with self.assertRaises(ValueError):editing.audio_filter((0,1),.75,1,"nonsense")
    def test_real_ducking_reduces_game_during_mic(self):
        # Distinct diagnostic tones, not music or a real speech sample.
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";plain=root/"plain.mp4";duck=root/"duck.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=4","-f","lavfi","-i","aevalsrc=0.16*sin(2*PI*440*t):s=48000:d=4","-f","lavfi","-i","aevalsrc=0.24*sin(2*PI*1200*t)*between(t\\,1\\,3):s=48000:d=4","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-c:a","pcm_s16le",str(src)))
            m=core.probe(src)
            for dst,profile in [(plain,"off"),(duck,"duck")]:
                core.export(m,0,4,dst,audio_track=0,mix_tracks=(0,1),audio_profile=profile,nvenc=False,quality="fast",fps=30,resolution="720")
            a,b=audio_samples(plain),audio_samples(duck)
            before=amplitude(b,8000,440,.3,.8);during=amplitude(b,8000,440,1.6,2.4)
            self.assertLess(during,before*.65)
            self.assertLess(during,amplitude(a,8000,440,1.6,2.4)*.65)
            self.assertGreater(amplitude(b,8000,1200,1.6,2.4),1000)
    def test_short_mic_does_not_cut_game(self):
        # The sidechain filter alone stops when the key stream ends. Padding to the
        # requested clip length keeps the game present until the end.
        graph=editing.audio_filter((0,1),.75,1,"duck",4).replace("[0:a:1]","[1:a:0]")
        raw=core.run(core.ffmpeg("-f","lavfi","-i","aevalsrc=0.16*sin(2*PI*440*t):s=8000:d=4","-f","lavfi","-i","aevalsrc=0.24*sin(2*PI*1200*t):s=8000:d=2","-filter_complex",graph,"-map","[a]","-t","4","-f","s16le","pipe:1"),timeout=10)
        values=array.array("h");values.frombytes(raw)
        self.assertAlmostEqual(len(values)/8000,4,delta=.03)
        self.assertGreater(amplitude(values,8000,440,3,3.8),1000)
    def test_real_single_mic_highpass(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"in.mkv";out=root/"mic.mp4"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-f","lavfi","-i","aevalsrc=0.10*sin(2*PI*25*t)+0.10*sin(2*PI*800*t):s=48000:d=2","-c:v","libx264","-c:a","pcm_s16le",str(src)))
            m=core.probe(src)
            core.export(m,0,2,out,audio_track=0,mic_track=0,audio_profile="speech",nvenc=False,quality="fast",fps=30,resolution="720")
            a=audio_samples(out)
            self.assertLess(amplitude(a,8000,25,.5,1.5),amplitude(a,8000,800,.5,1.5)*.25)
    def test_preset_keeps_nonexport(self):
        original={"watch":"my OBS","output":"my videos","speech":True,"audio_profile":"duck"}
        x=presets.apply(original,"Быстрая проверка • 720p")
        self.assertEqual(x["resolution"],"720");self.assertEqual(x["fps"],"30")
        for k,v in original.items():self.assertEqual(x[k],v)
        self.assertNotIn("resolution",original)

class TrackCheckTests(unittest.TestCase):
    def test_silence_and_correlation(self):
        silent=[0]*1600;signal=[int(4000*math.sin(2*math.pi*i/32)) for i in range(1600)]
        self.assertEqual(trackcheck.metrics(silent)["quiet"],1)
        self.assertEqual(trackcheck.correlation(signal,signal),1)
        self.assertIsNone(trackcheck.correlation(silent,signal))
        self.assertLess(trackcheck.metrics(signal)["rms"],0)
    def test_real_duplicate_tracks(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"rec.mkv"
            core.run(core.ffmpeg("-y","-f","lavfi","-i","color=c=black:s=320x180:r=30:d=2","-f","lavfi","-i","sine=frequency=440:duration=2","-map","0:v","-map","1:a","-map","1:a","-c:v","libx264","-c:a","pcm_s16le",str(src)))
            m=core.probe(src);result=trackcheck.inspect(m,1,0,1)
            self.assertGreater(result["correlation"],.99)
            self.assertIn("дублирующиеся",trackcheck.format_report(result,m,0,1))
            same=trackcheck.inspect(m,1,0,0);self.assertTrue(same["same_track"])
            self.assertEqual(len(same["tracks"]),1)

if __name__=="__main__":unittest.main()
