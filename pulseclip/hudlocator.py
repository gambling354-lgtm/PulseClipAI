"""Find text-like bright glyph groups in a HUD crop, independent of audio.
NumPy accelerates run-length connected components; optional, no trained model.
Candidates are not game events until verified by repeated OCR.
"""
from __future__ import annotations

def available():
    try:import numpy;return True
    except ImportError:return False

def components(mask,limit=12000):
    """4-connected run-length components; bounded even for noisy images."""
    import numpy as np
    parents=[];boxes=[];previous=[]
    def find(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]];i=parents[i]
        return i
    def union(a,b):
        a,b=find(a),find(b)
        if a==b:return
        parents[b]=a
        aa,bb=boxes[a],boxes[b]
        boxes[a]=[min(aa[0],bb[0]),min(aa[1],bb[1]),max(aa[2],bb[2]),max(aa[3],bb[3]),aa[4]+bb[4]]
    for y,row in enumerate(mask):
        points=np.flatnonzero(np.diff(np.r_[False,row,False]))
        current=[];j=0
        for l,r in zip(points[::2],points[1::2]):
            l,r=int(l),int(r);i=len(parents)
            if i>=limit:return []
            parents.append(i);boxes.append([l,y,r,y+1,r-l]);current.append((l,r,i))
            while j<len(previous) and previous[j][1]<l:j+=1
            k=j
            while k<len(previous) and previous[k][0]<=r:
                pl,pr,pi=previous[k]
                if pl<r and pr>l:union(i,pi)
                k+=1
        previous=current
    return [b for i,b in enumerate(boxes) if find(i)==i]

def overlap(a,b):
    l,t,r,d=a;ll,tt,rr,dd=b
    area=max(0,min(r,rr)-max(l,ll))*max(0,min(d,dd)-max(t,tt))
    return area/max(1,min((r-l)*(d-t),(rr-ll)*(dd-tt)))

def candidate_boxes(image,max_candidates=12):
    """Heuristic localization only. Excludes big bright panels and tiny noise."""
    import numpy as np
    h,w=image.shape
    rows=[]
    for threshold in (175,205):
        glyphs=[]
        for l,t,r,b,area in components(image>=threshold):
            gw,gh=r-l,b-t
            # Pixel bounds scale with the cropped image dimensions.
            if max(5,h*.012)<=gh<=h*.24 and 1<=gw<=gh*1.25 and .07<=area/(gw*gh)<=.95:
                glyphs.append((l,t,r,b))
        if len(glyphs)>450:continue
        # Horizontal lines with similar vertical centers and glyph heights.
        for seed in glyphs:
            sh=seed[3]-seed[1];cy=(seed[1]+seed[3])/2
            line=sorted((g for g in glyphs if .43*sh<=g[3]-g[1]<=2.05*sh and abs((g[1]+g[3])/2-cy)<=sh*.38),key=lambda q:q[0])
            group=[]
            def add(group):
                if not 5<=len(group)<=13:return
                l=min(g[0] for g in group);r=max(g[2] for g in group);t=min(g[1] for g in group);b=max(g[3] for g in group)
                gh=b-t;gw=r-l
                if not 1.5<=gw/gh<=9:return
                # Padded text region permits a changing number of digits.
                pad=max(3,round(gh*.24));horizontal=max(4,round(gh*.45))
                rect=(max(0,l-horizontal),max(0,t-pad),min(w,r+horizontal),min(h,b+pad))
                patch=image[rect[1]:rect[3],rect[0]:rect[2]]
                dark=float(np.mean(patch<120));bright=float(np.mean(patch>=threshold))
                if dark<.20 or not .015<bright<.65:return
                score=dark+.20*(1-abs(len(group)-5)/8)+min(.2,gh/h)
                rows.append((score,rect))
            for g in line:
                if group and g[0]-max(q[2] for q in group)>sh*.9:add(group);group=[]
                group.append(g)
            add(group)
    chosen=[]
    for score,rect in sorted(rows,reverse=True):
        if any(overlap(rect,old)>.72 for _,old in chosen):continue
        chosen.append((score,rect))
        if len(chosen)>=max_candidates:break
    return chosen

def verify_candidates(frames,region,ocr,stop=None,progress=lambda p,s:None):
    """Validate a unique candidate on at least 3 sampled frames. Do not select
    based only on shape/position; reject ambiguous candidate locations.
    """
    import numpy as np
    from . import core,playerkills
    if len(frames)<3:return None
    h,w=frames[0].shape
    candidates=[]
    # Stable bright elements (separators/labels) suppress moving world pixels;
    # individual frame candidates recover digits that change between samples.
    stack=np.stack(frames)
    stable=np.where(np.ptp(stack.astype(np.int16),axis=0)<45,np.median(stack,axis=0),0).astype(np.uint8)
    for frame in (stable,frames[0],frames[len(frames)//2]):
        for score,box in candidate_boxes(frame):
            if not any(overlap(box,b)>.75 for _,b in candidates):candidates.append((score,box))
    candidates=sorted(candidates,reverse=True)[:14]
    rx,ry,rw,rh=region;accepted=[]
    for i,(_,box) in enumerate(candidates):
        core.check_cancel(stop)
        l,t,r,b=box;vals=[]
        for frame in frames:
            crop=np.ascontiguousarray(frame[t:b,l:r])
            if crop.size==0:continue
            gh,gw=crop.shape
            # White digits on dark HUD; use unmodified grayscale on failure.
            value=ocr(f"P5\n{gw} {gh}\n255\n".encode()+crop.tobytes())
            if value is None:
                binary=np.where(crop>=175,255,0).astype(np.uint8)
                value=ocr(f"P5\n{gw} {gh}\n255\n".encode()+binary.tobytes())
            if value is not None:vals.append(value)
            # If even all remaining samples cannot reach 3, skip this box.
        if len(vals)>=3 and all(all(y>=x for x,y in zip(a,b)) for a,b in zip(vals,vals[1:])):
            # A tight glyph candidate is good for localization but may clip
            # different digits later (or at the source's native resolution).
            # Pad asymmetrically to preserve a growing K/D/A string.
            # Favor a short extension along the line, without adding the
            # surrounding bright world pixels above the HUD text.
            ll=max(0,l-max(1,round((r-l)*.025)));rr=min(w,r+max(3,round((r-l)*.34)))
            tt=t;bb=min(h,b+max(2,round((b-t)*.13)))
            roi=(rx+ll/w*rw,ry+tt/h*rh,(rr-ll)/w*rw,(bb-tt)/h*rh)
            try:
                playerkills.validate_roi(roi)
                if not any(overlap(box,other)>.6 for other,_ in accepted):accepted.append((box,roi))
            except ValueError:pass
        progress((i+1)/max(1,len(candidates)),"Уточнение области K/D/A по форме цифр")
    return accepted[0][1] if len(accepted)==1 else None

def split_digits(pgm):
    """Return three isolated grayscale digit crops only if two slash-shaped
    components are unambiguous. Used as a conservative Tesseract fallback.
    """
    import numpy as np,re
    match=re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\s",pgm)
    if not match:return None
    w,h=map(int,match.groups())
    if not 20<=w<=1600 or not 16<=h<=500 or len(pgm)<w*h:return None
    a=np.frombuffer(pgm[-w*h:],dtype=np.uint8).reshape(h,w)
    mask=a>=175;slashes=[]
    for l,t,r,b,area in components(mask):
        gh,gw=b-t,r-l
        if not h*.20<=gh<=h*.95 or not .16<=gw/gh<=.65 or not .10<=area/(gw*gh)<=.55:continue
        tile=mask[t:b,l:r];q=max(1,gh//3);top=np.nonzero(tile[:q])[1];bottom=np.nonzero(tile[-q:])[1]
        if len(top)<2 or len(bottom)<2:continue
        slope=(float(top.mean())-float(bottom.mean()))/gw
        if slope>=.35 and np.ptp(top)/gw<.80 and np.ptp(bottom)/gw<.80:slashes.append((l,t,r,b))
    if len(slashes)!=2:return None
    left,right=sorted(slashes);lh=left[3]-left[1];rh=right[3]-right[1]
    if abs(lh-rh)>max(lh,rh)*.30 or abs(left[1]-right[1])>max(lh,rh)*.25 or right[0]-left[2]<3:return None
    # Crop only the digit row, isolate it on a clean black canvas. Require
    # substantial bright evidence in each slot to avoid inventing a missing digit.
    top=max(0,min(left[1],right[1])-max(2,lh//8));bottom=min(h,max(left[3],right[3])+max(2,lh//8))
    regions=[(0,left[0]),(left[2],right[0]),(right[2],w)]
    out=[]
    for l,r in regions:
        if r-l<4:return None
        patch=mask[top:bottom,l:r];yy,xx=np.nonzero(patch)
        if len(xx)<10:return None
        digit=patch[yy.min():yy.max()+1,xx.min():xx.max()+1]
        dh,dw=digit.shape
        if dh<lh*.40 or dw>dh*2.1:return None
        pad=max(5,dh//5)
        image=np.zeros((dh+2*pad,dw+2*pad),dtype=np.uint8);image[pad:pad+dh,pad:pad+dw]=digit.astype(np.uint8)*255
        oh,ow=image.shape;out.append(f"P5\n{ow} {oh}\n255\n".encode()+image.tobytes())
    return out

def verify_text_clusters(frames,region,clusters,ocr,stop=None):
    """Retry partial TSV matches using tighter OCR, including split-digit fallback.
    At least three valid samples and a unique spatial location are required.
    """
    import numpy as np
    from . import core,playerkills
    if len(frames)<3:return None
    h,w=frames[0].shape;rx,ry,rw,rh=region
    accepted=[]
    for base,matches in sorted(clusters,key=lambda c:-len(c[1]))[:8]:
        core.check_cancel(stop)
        x,y,bw,bh=base
        variants=[base,(max(rx,x-bw*.08),max(ry,y-bh*.03),bw*1.25,bh*1.12)]
        best=None
        for roi in variants:
            try:roi=playerkills.validate_roi(roi)
            except ValueError:continue
            l=max(0,int((roi[0]-rx)/rw*w));t=max(0,int((roi[1]-ry)/rh*h))
            r=min(w,int((roi[0]+roi[2]-rx)/rw*w));b=min(h,int((roi[1]+roi[3]-ry)/rh*h))
            if r-l<20 or b-t<15:continue
            vals=[]
            for frame in frames:
                part=np.ascontiguousarray(frame[t:b,l:r])
                ph,pw=part.shape
                value=ocr(f"P5\n{pw} {ph}\n255\n".encode()+part.tobytes())
                if value is not None:vals.append(value)
            if len(vals)>=3 and all(all(v>=u for u,v in zip(a,b)) for a,b in zip(vals,vals[1:])):
                score=len(vals)
                if best is None or score>best[0]:best=(score,roi)
        if best:
            roi=best[1]
            if not any(abs(roi[0]-other[0])<.025 and abs(roi[1]-other[1])<.018 for other in accepted):accepted.append(roi)
    return accepted[0] if len(accepted)==1 else None
