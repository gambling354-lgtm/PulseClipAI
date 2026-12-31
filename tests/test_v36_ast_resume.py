"""AST transport/caching tests with a simulated runner, NOT pretrained weights."""
import json
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from pulseclip import core,neural_audio as n,audioscan
from pulseclip.cache import FeatureCache

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.src=self.root/"silence.wav"
        with wave.open(str(self.src),"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(bytes(8000*40*2))
        self.media=core.Media(str(self.src),40,1,1,[{}])
        self.model=self.root/"model";self.model.mkdir();(self.model/"config.json").write_text("{}")
        self.runner=self.root/"runner.py";self.counter=self.root/"requests.jsonl"
        self.runner.write_text("""import json,sys,time
from pathlib import Path
spec=json.loads(Path(sys.argv[3]).read_text())
counter=Path(sys.argv[2]).parent/'requests.jsonl'
with counter.open('a') as f:f.write(json.dumps([x['time'] for x in spec['windows']])+'\\n')
rows=[]
for item in spec['windows']:
    t=item['time'];rows.append({'time':t,'labels':{'Laughter':.9} if t!=15 else {'Speech':.8}})
    p=Path(spec['result']);tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps({'device':'cpu','rows':rows}));tmp.replace(p)
    time.sleep(.55)
""",encoding="utf-8")
        self.cache=FeatureCache(self.root/"cache",self.src)
    def tearDown(self):self.temp.cleanup()
    def analyze(self,times,stop=None,progress=lambda *a:None,device="cpu"):
        hits=[{"time":float(t),"strength":.9} for t in times]
        with patch.object(n,"paths",return_value=(Path(sys.executable),self.runner,self.model)),patch.object(audioscan,"cached_scan",return_value=({0:[-80.]*40},None)):
            return n.analyze(self.media,0,hits,stop,progress,lambda s:None,{"neural_device":device},self.cache)
    def requests(self):
        return [json.loads(x) for x in self.counter.read_text().splitlines()] if self.counter.exists() else []
    def test_real_subprocess_cancel_and_resume_with_negative_window(self):
        stop=threading.Event()
        def progress(p,s):
            if "окон" in s and p>=.55 and p<1:stop.set()
        with self.assertRaises(core.Cancelled):self.analyze([5,15,25],stop,progress)
        key=["ast-window-cache-v2",0,n.model_signature(self.runner,self.model),"cpu"]
        partial=self.cache.get(key)
        self.assertTrue(partial);self.assertLess(len(partial),3)
        prior={r["time"] for r in partial}
        final=self.analyze([5,15,25])
        self.assertEqual([x["time"] for x in final],[5,25])
        self.assertEqual(set(self.requests()[-1]),{5.,15.,25.}-prior)
        before=self.requests()
        self.assertEqual(self.analyze([5,15,25]),final)
        self.assertEqual(self.requests(),before)
        self.assertEqual({r["time"] for r in self.cache.get(key)},{5.,15.,25.})
    def test_changed_selection_reuses_intersection(self):
        self.analyze([5,15,25]);out=self.analyze([5,15,35])
        self.assertEqual(self.requests()[-1],[35.])
        self.assertEqual([h["time"] for h in out],[5,35])
    def test_successful_exit_with_incomplete_windows_is_not_complete(self):
        self.runner.write_text(self.runner.read_text().replace("for item in spec['windows']:","for item in spec['windows'][:1]:"))
        with self.assertRaises(core.MediaError):self.analyze([5,15])
        key=["ast-window-cache-v2",0,n.model_signature(self.runner,self.model),"cpu"]
        self.assertEqual([r["time"] for r in self.cache.get(key)],[5.])
        out=self.analyze([5,15])
        self.assertEqual([h["time"] for h in out],[5.])
        self.assertEqual(self.requests()[-1],[15.])
    def test_runner_atomic_writer(self):
        import importlib.util
        script=Path(__file__).resolve().parents[1]/"installer"/"audio_model_runner.py"
        spec=importlib.util.spec_from_file_location("ast_runner_test",script)
        runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
        dest=self.root/"result.json"
        runner.write_result(dest,"cpu",[{"time":5,"labels":{}}])
        self.assertEqual(json.loads(dest.read_text())["rows"][0]["time"],5)
        runner.write_result(dest,"cuda",[{"time":5,"labels":{}},{"time":15,"labels":{}}])
        self.assertEqual(len(json.loads(dest.read_text())["rows"]),2)
        self.assertFalse(dest.with_suffix(".tmp").exists())
    def test_model_or_device_change_invalidates(self):
        self.analyze([5]);self.analyze([5],device="auto")
        self.assertEqual(len(self.requests()),2)
        (self.model/"config.json").write_text('{"different":true}')
        self.analyze([5])
        self.assertEqual(len(self.requests()),3)
    def test_malformed_and_empty_results(self):
        rows=[{"time":5,"labels":{"Speech":.9}},{"time":10,"labels":{"Laughter":float("nan")}},
              {"time":20,"labels":{"Laughter":1.1}},{"time":25,"labels":{"Laughter":.9}},
              {"time":100,"labels":{}},{"time":15,"labels":{"Laughter":True}}]
        out=n.validated_rows(rows,40,{5.,10.,20.,25.})
        self.assertEqual(out,{5.:{"time":5.,"labels":{}},25.:{"time":25.,"labels":{"Laughter":.9}}})
    def test_empty_model_not_installed(self):
        with patch.object(n,"paths",return_value=(self.root/"missing",self.runner,self.model)):
            self.assertEqual(n.analyze(self.media,0,[],None,lambda *a:None,lambda s:None,{"neural_device":"cpu"},self.cache),[])
    def test_choice_rejects_nonfinite_times(self):
        self.assertEqual(n.choose([{"time":float("nan"),"strength":1},{"time":5,"strength":.9}],40),[5.])

if __name__=="__main__":unittest.main()
