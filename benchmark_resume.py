"""Reproducible 65-minute OCR checkpoint stress test.

No gameplay, actual OCR or GPU inference: the frame source and OCR callback
are synthetic. This measures exact event parity, number of OCR invocations
and local checkpoint size, not actual match analysis wall time.
"""
from pathlib import Path
import tempfile,time
from unittest.mock import patch
from pulseclip import playerkills as p,core
from pulseclip.cache import FeatureCache

def main():
    with tempfile.TemporaryDirectory() as d:
        d=Path(d);src=d/"synthetic.bin";src.write_bytes(b"synthetic identity")
        m=core.Media(str(src),3900,1920,1080,[]);roi=(.8,.05,.06,.02)
        _,_,w,h=p._pixels(m,roi)
        size=min(640,max(160,w*3))*min(180,max(40,h*3))
        expected=list(range(100,3700,115));cache=FeatureCache(d/"cache",src)
        def run(cut=None,checkpoint=None):
            calls=[0]
            def blocks(*args):
                for i in range(3900):
                    if i==cut:raise core.Cancelled()
                    code=bytes([123,i//170+1,i%170+1])
                    yield code+bytes([50])*(size-len(code))
            def ocr(image):
                calls[0]+=1;raw=image[-size:]
                if raw[0]!=123:return None
                i=(raw[1]-1)*170+raw[2]-1
                return (sum(t<=i for t in expected),0,0)
            start=time.perf_counter()
            with patch.object(core,"pipe_blocks",side_effect=blocks),patch.object(core,"ffmpeg",return_value=["ffmpeg"]):
                try:result=p.scan(m,roi,ocr=ocr,checkpoint=checkpoint)
                except core.Cancelled:result=None
            return result,calls[0],time.perf_counter()-start
        baseline,bc,bt=run()
        run(2700,cache)
        partial=cache.get(p.checkpoint_key(roi,1.,False))
        bytes_on_disk=sum(f.stat().st_size for f in (d/"cache").glob("*.json"))
        result,rc,rt=run(checkpoint=cache)
        assert baseline[0]==result[0] and result[1]["resumed_frames"]==2700
        print("Synthetic events:",sum(e.count for e in result[0]))
        print("Saved frames:",len(partial["rows"]),"checkpoint bytes:",bytes_on_disk)
        print("Baseline OCR invocations:",bc,"resumed invocation count:",rc)
        print("Mock-only wall time:",round(bt,3),round(rt,3),"seconds (not video/OCR benchmark)")
if __name__=="__main__":main()
