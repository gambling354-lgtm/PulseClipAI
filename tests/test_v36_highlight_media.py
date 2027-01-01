"""Small synthetic MKV with two independent tracks and synthetic GSI journal."""
import json, tempfile, unittest, wave, shutil
from pathlib import Path
from dataclasses import asdict
from unittest.mock import patch
import numpy as np
from pulseclip import core, storage, gsi, studio_worker
from pulseclip.cache import fingerprint

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg unavailable")
class MediaTest(unittest.TestCase):
    def test_hybrid_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);n=160;rate=8000
            rng=np.random.default_rng(42);t=np.arange(n*rate)/rate
            game=rng.normal(0,.001,len(t))
            for a,b in [(35,77),(114,127)]:
                m=(t>=a)&(t<b);game[m]+=.11*rng.normal(0,1,m.sum())
            mic=rng.normal(0,.001,len(t))
            for at in [81,81.4,81.8,82.2,82.6,144,144.4,144.8,145.2,145.6]:
                m=(t>=at)&(t<at+.23)
                mic[m]+=.2*rng.normal(0,1,m.sum())+.22*np.sin(2*np.pi*310*t[m])
            for name,x in [('game',game),('mic',mic)]:
                with wave.open(str(p/(name+'.wav')),'wb') as w:
                    w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate)
                    w.writeframes((x*32768).clip(-32768,32767).astype('<i2').tobytes())
            rec=p/'synthetic.mkv'
            core.run(core.ffmpeg('-y','-f','lavfi','-i',f'color=c=black:s=320x180:r=8:d={n}',
                '-f','lavfi','-i',f'testsrc2=s=320x180:r=8:d={n}','-i',p/'game.wav','-i',p/'mic.wav',
                '-filter_complex_threads',1,'-filter_complex',"[0:v][1:v]overlay=enable='between(t,35,77)+between(t,114,127)'[v]",
                '-map','[v]','-map','2:a','-map','3:a','-c:v','libx264','-threads','2','-preset','ultrafast','-c:a','pcm_s16le',rec),None,timeout=90)
            m=core.probe(rec);identity=fingerprint(rec)
            with patch.object(storage,'ROOT',p/'state'):
                gsi.save(storage.ROOT,rec,{'version':1,'duration':m.duration,'complete':True,
                    'reason':'Synthetic test journal','events':[{'time':47,'count':1,'uncertainty':.2},{'time':73,'count':1,'uncertainty':.2}]})
                r=studio_worker.execute({'kind':'analyze','mode':'hybrid','media':asdict(m),'identity':identity,
                    'game':0,'mic':1,'prefs':{'personalize':False,'reaction_limit':10,'extra_limit':8},'cache':False},None,lambda *a:None,lambda s:None)
            clips=r['clips'];kills=[c for c in clips if c['score_details'].get('player_kills')]
            self.assertEqual(len(kills),1)
            self.assertEqual(kills[0]['score_details']['times'],[47,73])
            self.assertEqual(kills[0]['score_details']['player_kills'],2)
            self.assertTrue(kills[0]['score_details']['has_combat_candidate'])
            self.assertTrue(kills[0]['score_details']['has_voice_reaction'])
            self.assertGreaterEqual(kills[0]['end'],83)
            self.assertTrue(any(c['start']<=120<=c['end'] and c['score_details'].get('combat_points') for c in clips))
            self.assertTrue(any(c['start']<=145<=c['end'] and c['score_details'].get('voice_reaction') for c in clips))
            self.assertTrue(all(0<=c['start']<c['end']<=m.duration for c in clips))
if __name__=="__main__":unittest.main()
