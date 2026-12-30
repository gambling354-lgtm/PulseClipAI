"""Evaluate output against independently annotated source-time moments."""
from __future__ import annotations
import math
def evaluate(clips,annotations,tolerance=0):
    if not math.isfinite(tolerance) or not 0<=tolerance<=10:raise ValueError("Допуск: 0–10 секунд")
    truth=list(annotations);matches=[]
    for c in clips:
        anchor=c.anchor if c.anchor is not None else (c.start+c.end)/2
        eligible=[i for i,a in enumerate(truth) if c.start-tolerance<=float(a["time"])<=c.end+tolerance]
        eligible.sort(key=lambda i:(abs(float(truth[i]["time"])-anchor),i))
        matches.append(eligible)
    # Maximum one-to-one bipartite matching, not greedy coverage.
    owner={}
    def augment(j,seen):
        for i in matches[j]:
            if i in seen:continue
            seen.add(i)
            if i not in owner or augment(owner[i],seen):
                owner[i]=j;return True
        return False
    for j in sorted(range(len(clips)),key=lambda j:(len(matches[j]),j)):augment(j,set())
    covered={i for m in matches for i in m};tp=len(owner)
    precision=tp/len(clips) if clips else 0.
    recall=tp/len(truth) if truth else 0.
    return {"annotations":len(truth),"clips":len(clips),"matched":tp,"precision":round(precision,4),"recall":round(recall,4),"f1":round(2*precision*recall/(precision+recall),4) if precision+recall else 0.,"coverage":round(len(covered)/len(truth),4) if truth else 0.,"covered":len(covered),"missed":[truth[i] for i in range(len(truth)) if i not in covered],"unmatched_clips":[j for j in range(len(clips)) if j not in set(owner.values())],"tolerance":tolerance}
def format_report(r):
    return (f"Разметка: {r['annotations']} моментов • клипов: {r['clips']}\n"
            f"Совпадений 1:1: {r['matched']}\n"
            f"Точность: {r['precision']:.0%} • полнота: {r['recall']:.0%} • F1: {r['f1']:.0%}\n"
            f"Покрытие всех размеченных моментов: {r['covered']}/{r['annotations']} ({r['coverage']:.0%})\n"
            f"Допуск: ±{r['tolerance']} с. Неоценённые клипы считаются несовпадениями; качество зависит от полноты ручной разметки.")
