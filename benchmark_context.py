"""Reproducible boundary-refinement benchmark on artificial speech/event timestamps."""
import time
from pulseclip import clipcontext, core, review

def main():
    duration=3600;target=12;cap=15
    anchors=list(range(20,3560,30))
    segments=[{"start":a-8,"end":a-4,"text":"Предшествующая искусственная реплика"} for a in anchors]+[{"start":a+3,"end":a+7,"text":"Последующая искусственная реплика"} for a in anchors]
    index=clipcontext.SpeechIndex(segments)
    before=after=covered=0;clips=[]
    t=time.perf_counter()
    for a in anchors:
        start,end,q=clipcontext.refine(a,(a-6,a+6),target,duration,index,[(a-3,a+5,1.0)],cap)
        before+=q["context_cuts_before"];after+=q["context_cuts_after"];covered+=q["context_coverage"]
        assert 0<=start<=a<=end<=duration and end-start<=cap+1e-8
        clips.append(core.Clip(start,end,75,[]))
    elapsed=time.perf_counter()-t
    # Montage export supports at most 100 candidates.
    plan=review.montage_plan(clips[:100],90,"hook")
    print(f"Represented recording: {duration} s; candidate windows: {len(anchors)}")
    print(f"Boundary cuts through artificial utterances: {before} before / {after} after")
    print(f"Mean measured event span coverage: {covered/len(anchors):.2%}")
    print(f"Boundary-only computation: {elapsed:.3f} s")
    print(f"Montage selection: {len(plan['selected'])} clips, {plan['duration']:.2f} s source duration within 90 s budget")
    print("Synthetic timestamp patterns, not real-match detection precision or full-video processing time.")
if __name__=="__main__":main()
