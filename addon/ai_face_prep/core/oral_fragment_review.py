"""Manual mouth-fragment inspection. Selection only, no geometry changes."""
import math
from collections import Counter, defaultdict
from .oral_island_cleanup import _components, _edge


def find_review_fragments(points, edges, faces, bounds, protected=()):
    """Return face indices of disconnected open components in the mouth ROI.
    These are review candidates, not certified geometry defects.
    """
    if not points or len(bounds)!=3 or any(
        len(pair)!=2 or not all(math.isfinite(x) for x in pair) or pair[0]>=pair[1]
        for pair in bounds):
        return [],0
    comps, labels = _components(len(points),edges)
    if len(comps)<2:
        return [],0
    protected_labels={max(range(len(comps)),key=lambda k:len(comps[k]))}
    protected_labels.update(labels[i] for i in protected if 0<=i<len(points))
    by_label=defaultdict(list)
    for i,f in enumerate(faces):
        if len(f)>=3:by_label[labels[f[0]]].append((i,f))
    out=[]; count=0
    for k,ids in enumerate(comps):
        if k in protected_labels or not 3<=len(ids)<=700:
            continue
        if not all(all(math.isfinite(x) and lo<=x<=hi
                       for x,(lo,hi) in zip(points[i],bounds)) for i in ids):
            continue
        fs=by_label.get(k,[])
        if not 1<=len(fs)<=1400:continue
        ec=Counter(_edge(a,b) for _,f in fs for a,b in zip(f,f[1:]+f[:1]))
        if not any(v==1 for v in ec.values()):continue
        out.extend(i for i,_ in fs);count+=1
    return sorted(out),count
