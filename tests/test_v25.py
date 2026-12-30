import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from pulseclip import storage, selection, episodes, events, core, ranking

class DotaRecallTests(unittest.TestCase):
    def test_dota_profile_is_game_and_visual_weighted(self):
        self.assertGreater(ranking.PROFILES['dota'][0], ranking.PROFILES['dota'][1])
        self.assertGreater(ranking.PROFILES['dota'][2], ranking.PROFILES['dota'][1])

    def test_single_visual_peak_is_not_lost(self):
        n=180; game=[.02]*n; mic=[.01]*n; motion=[.02]*n
        for i in range(34,42): motion[i]=.92
        rows,_=selection.smart_evidence(game,mic,motion,n,'dota')
        peaks=selection.smart_peaks(rows,60,30,.07,'dota')
        self.assertTrue(any(34<=p[1]<=42 for p in peaks),peaks)

    def test_single_game_audio_peak_is_not_lost(self):
        n=180; game=[.02]*n; mic=[.01]*n; motion=[.02]*n
        for i in range(112,120): game[i]=.95
        rows,_=selection.smart_evidence(game,mic,motion,n,'dota')
        peaks=selection.smart_peaks(rows,60,30,.07,'dota')
        self.assertTrue(any(112<=p[1]<=120 for p in peaks),peaks)

    def test_two_distinct_events_less_than_previous_spacing_are_candidates(self):
        n=120; game=[.01]*n; mic=[.01]*n; motion=[.01]*n
        for i in range(20,24):game[i]=.9
        for i in range(29,33):motion[i]=.9
        rows,_=selection.smart_evidence(game,mic,motion,n,'dota')
        peaks=selection.smart_peaks(rows,60,30,.07,'dota')
        self.assertTrue(any(20<=p[1]<=24 for p in peaks),peaks)
        self.assertTrue(any(29<=p[1]<=33 for p in peaks),peaks)

    def test_combat_detector_accepts_strong_one_channel_with_weaker_corroboration(self):
        n=180;game=[.03]*n;motion=[.03]*n
        for i in range(40,56):game[i]=.82;motion[i]=.22
        hits=episodes.combat(game,motion,n,target=60,recall=True)
        self.assertTrue(any(h['start']<=40 and h['end']>=55 for h in hits),hits)


    def test_longer_dota_context_keeps_more_before_and_after(self):
        hit={"start":30.,"end":55.,"focus_start":32.,"focus_end":53.}
        a,b=episodes.context_bounds(hit,120,before=12,after=18,max_clip=0)
        self.assertEqual((a,b),(18.,73.))

    def test_generic_killfeed_ocr_text_is_classified(self):
        labels=events.classify('Axe killed Crystal Maiden')
        self.assertIn('OCR: возможное убийство в ленте',labels)

    def test_killfeed_ocr_uses_right_hud_crop(self):
        media=core.Media('dummy.mkv',60,1920,1080,[])
        detector=core.DotaOCR(region='killfeed')
        calls=[]
        def fake_run(args,*a,**kw):
            calls.append(args)
            if '--list-langs' in args:return b'eng\n'
            return b'fake-image'
        with patch.object(core,'binary',return_value='tesseract'), patch.object(core,'run',side_effect=fake_run), patch.object(core.DotaOCR,'ocr',return_value='Axe killed Crystal Maiden'):
            out=detector.detect(media,[10],None,lambda x:None,offsets=(0,))
        self.assertIn(10,out)
        frame_call=next(args for args in calls if '-vf' in args)
        vf=frame_call[frame_call.index('-vf')+1]
        self.assertIn('crop=iw*0.42:ih*0.34:iw*0.58:0',vf)

class V25SettingsTests(unittest.TestCase):
    def test_v24_defaults_migrate_to_high_recall_defaults(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            Path(d,'settings.json').write_text(json.dumps({'_schema':2,'count':20,'length':45,'min_score':'10','profile':'balanced'}),encoding='utf-8')
            cfg=storage.settings()
            self.assertEqual((cfg['count'],cfg['length'],cfg['min_score'],cfg['profile']),(30,60,'0','dota'))

    def test_explicit_user_settings_survive_migration(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            Path(d,'settings.json').write_text(json.dumps({'_schema':2,'count':8,'length':30,'min_score':'25','profile':'reaction'}),encoding='utf-8')
            cfg=storage.settings()
            self.assertEqual((cfg['count'],cfg['length'],cfg['min_score'],cfg['profile']),(8,30,'25','reaction'))

    def test_schema_three_is_written(self):
        with tempfile.TemporaryDirectory() as d,patch.object(storage,'ROOT',Path(d)):
            storage.save_settings(storage.DEFAULTS)
            data=json.loads(Path(d,'settings.json').read_text(encoding='utf-8'))
            self.assertEqual(data['_schema'],3)


class DotaHighRecallMediaIntegration(unittest.TestCase):
    @unittest.skipUnless(__import__('shutil').which('ffmpeg') and __import__('shutil').which('ffprobe'), 'FFmpeg required')
    def test_synthetic_long_combat_creates_longer_context_clip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'dota_long_event.mkv'
            graph='[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]'
            audio="volume='if(between(t,20,45),1,0)':eval=frame"
            core.run(core.ffmpeg('-f','lavfi','-i','color=c=black:s=640x360:r=10:d=20',
                '-f','lavfi','-i','testsrc2=s=640x360:r=10:d=25',
                '-f','lavfi','-i','color=c=black:s=640x360:r=10:d=30',
                '-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=75',
                '-filter_complex',graph,'-map','[v]','-map','3:a','-af',audio,
                '-c:v','libx264','-preset','ultrafast','-c:a','aac',src),timeout=120)
            media=core.probe(src);trace={}
            clips=core.analyze(media,0,None,count=30,length=60,profile='dota',min_score=0,
                detect_episodes=True,detect_killfeed=False,fast_audio=False,guard_motion=False,trace=trace.update)
            self.assertTrue(trace.get('episodes'),trace)
            self.assertTrue(clips,trace)
            self.assertGreaterEqual(clips[0].end-clips[0].start,50.0,clips[0])
            self.assertIn('Сохранён полный обнаруженный игровой эпизод с запасом до и после',clips[0].reasons)

if __name__=='__main__':unittest.main()
