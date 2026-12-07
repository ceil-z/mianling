"""Depth-confirmed mouth-local cleanup for disconnected open sheets.
GPL-3.0-or-later. Coordinates are (lateral, forward, up), in world space.
The reference is captured before mouth surgery; it is never rebuilt from
the generated oral cavity. This prevents a new inner wall from being mistaken
for the original facial envelope.
"""
# Modified 2026-12-06, MianLing AI Face Prep 3.1.2.
import math
from collections import Counter, defaultdict
import numpy as np

from .oral_island_cleanup import _components, _edge


def _triangle_fan(faces):
    # The supplied GLB is triangulated. For other meshes, only use triangles
    # and convex-ish quad fans as conservative projection evidence.
    return [(f[0], f[j], f[j + 1]) for f in faces if 3 <= len(f) <= 4
            for j in range(1, len(f) - 1)]


def _front_depth(tris, samples):
    """Frontmost triangle hit at the same lateral and vertical coordinate.
    No raycast through unrelated eyes/hair: tris come only from the face shell.
    """
    if not len(tris):
        return np.full(len(samples), np.nan)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    dx, dz = b[:, 0]-a[:, 0], b[:, 2]-a[:, 2]
    ex, ez = c[:, 0]-a[:, 0], c[:, 2]-a[:, 2]
    det = dx*ez-dz*ex
    # Scale-independent projected degeneracy test.
    scale = max(float(np.max(np.abs(dx))), float(np.max(np.abs(dz))),
                float(np.max(np.abs(ex))), float(np.max(np.abs(ez))), 1e-12)
    valid = np.abs(det) > 1e-10*scale*scale
    out = []
    for q in samples:
        ux, uz = q[0]-a[:, 0], q[2]-a[:, 2]
        u = np.divide(ux*ez-uz*ex, det, out=np.zeros_like(det), where=valid)
        v = np.divide(dx*uz-dz*ux, det, out=np.zeros_like(det), where=valid)
        hit = valid & (u>=-1e-7) & (v>=-1e-7) & (u+v<=1+1e-7)
        depth = a[:, 1]+u*(b[:, 1]-a[:, 1])+v*(c[:, 1]-a[:, 1])
        out.append(float(depth[hit].max()) if hit.any() else np.nan)
    return np.asarray(out)


def build_oral_reference(positions, edges, faces, rim, cx, mouth_z,
                         mouth_width, lip_forward, head_height, head_depth,
                         chin_z):
    """Select the original facial shell and establish a bounded mouth region.
    A real boundary loop, when available, is stronger than estimated landmarks.
    Return None on uncertain input instead of widening the region arbitrarily.
    """
    p = np.asarray(positions, dtype=float)
    h, d, w = float(head_height), float(head_depth), float(mouth_width)
    if len(p)<64 or not all(math.isfinite(v) for v in
            (cx,mouth_z,w,lip_forward,h,d,chin_z)) or min(h,d,w)<=0:
        return None
    if not .035*h <= w <= 1.15*h:
        return None
    components, labels0 = _components(len(p), edges)
    labels = np.asarray(labels0, dtype=int)
    rim = list(dict.fromkeys(rim))
    use_rim = False
    if len(rim)>=6 and all(0<=i<len(p) for i in rim):
        rp = p[rim]
        rw = float(np.ptp(rp[:,0]))
        rc = float((rp[:,0].min()+rp[:,0].max())*.5)
        rz = float(np.median(rp[:,2]))
        # The loop must agree with the analyzer; do not select a nostril or eye.
        if (len(set(labels[rim]))==1 and .45*w<=rw<=1.8*w
                and abs(rc-cx)<=.18*h and abs(rz-mouth_z)<=.15*h
                and abs(float(rp[:,1].max())-lip_forward)<=.25*d):
            use_rim = True
            cx, mouth_z, w = rc, rz, rw
            lip_forward = float(rp[:,1].max())
            rim_low, rim_high = float(rp[:,2].min()), float(rp[:,2].max())
            shell_id = int(labels[rim[0]])
    if not use_rim:
        rim_low, rim_high = mouth_z-.025*h, mouth_z+.025*h
        near = ((abs(p[:,0]-cx)<=.70*w) &
                (abs(p[:,2]-mouth_z)<=.17*h) &
                (p[:,1]>=lip_forward-.55*d) &
                (p[:,1]<=lip_forward+.14*d))
        counts = np.bincount(labels[near], minlength=len(components))
        # Do not let a small disconnected plate be its own reference shell.
        eligible = [k for k, c in enumerate(components) if len(c)>=128 and counts[k]>=24]
        if not eligible:
            return None
        shell_id = max(eligible, key=lambda k:(counts[k],len(components[k])))
    if len(components[shell_id])<128:
        return None

    # Unlike 3.1.1, extend the lower region below the measured inner rim.
    # Keep an absolute chin guard and a narrow lateral mouth footprint.
    xmin, xmax = cx-.64*w, cx+.64*w
    zmin = max(chin_z+.025*h, rim_low-max(.105*h,.25*w))
    zmax = rim_high+max(.045*h,.10*w)
    fmin, fmax = lip_forward-.55*d, lip_forward+.07*d
    if zmin>=zmax:
        return None
    shell_faces = [f for f in faces if int(labels[f[0]])==shell_id and len(f)>=3]
    tids = _triangle_fan(shell_faces)
    if not tids:
        return None
    tris = p[np.asarray(tids,dtype=int)]
    # Retain triangles overlapping the projected mouth bounding rectangle;
    # keep back triangles too, so the frontmost intersection is well defined.
    keep = ((tris[:,:,0].min(1)<=xmax)&(tris[:,:,0].max(1)>=xmin)&
            (tris[:,:,2].min(1)<=zmax)&(tris[:,:,2].max(1)>=zmin))
    tris = tris[keep]
    if len(tris)<8:
        return None

    # Remember original shell boundary positions for UV/split seam protection.
    count = Counter(_edge(a,b) for f in shell_faces
                    for a,b in zip(f,f[1:]+f[:1]))
    seam = [(p[a].copy(),p[b].copy()) for (a,b),n in count.items()
            if n==1 and min(p[a,0],p[b,0])<=xmax and max(p[a,0],p[b,0])>=xmin
            and min(p[a,2],p[b,2])<=zmax and max(p[a,2],p[b,2])>=zmin]
    return {"triangles":tris, "bounds":((xmin,xmax),(fmin,fmax),(zmin,zmax)),
            "head_height":h, "head_depth":d, "shell_id":shell_id,
            "original_labels":labels, "original_seams":seam,
            "used_measured_rim":use_rim}


def select_recessed_oral_sheets(positions, edges, faces, rim, protected, reference,
                                original=False):
    """Select detached open sheets demonstrably behind the original facial shell.
    The whole fragment must be local. Keep genuine seams, closed volumes,
    the largest component and every rim/explicitly protected component.
    """
    report = {"islands":0,"vertices":0,"faces":0,"depth_candidates":0,
              "depth_rejected":0,"seam_protected":0,"seam_vertex_indices":[]}
    if reference is None or not positions:
        return [], report
    p = np.asarray(positions,dtype=float)
    comps, labels0 = _components(len(p), edges)
    labels = np.asarray(labels0,dtype=int)
    if len(comps)<2:
        return [],report
    protected_labels = {max(range(len(comps)),key=lambda k:len(comps[k]))}
    protected_labels.update(int(labels[i]) for i in set(rim)|set(protected)
                            if 0<=i<len(p))
    if original:
        if len(reference["original_labels"])!=len(p):
            return [],report
        protected_labels.add(reference["shell_id"])
    h,d=reference["head_height"],reference["head_depth"]
    bounds=np.asarray(reference["bounds"],dtype=float)
    # Include components created from larger old mouth plates, but never
    # arbitrary large parts. 700 matches the old tongue cleanup upper limit.
    by_label=defaultdict(list)
    for face in faces:
        if len(face)>=3:
            by_label[int(labels[face[0]])].append(face)
    tolerance=max(1e-9,.00004*h)
    recess=max(.0035*h,.0015*d)
    seams=reference["original_seams"]
    accepted=[]
    for k, ids in enumerate(comps):
        if k in protected_labels or not 3<=len(ids)<=700:
            continue
        q=p[ids]
        if not np.isfinite(q).all() or not ((q>=bounds[:,0])&(q<=bounds[:,1])).all():
            continue
        fs=by_label.get(k,[])
        if not 1<=len(fs)<=1400:
            continue
        ec=Counter(_edge(a,b) for f in fs for a,b in zip(f,f[1:]+f[:1]))
        border=[(a,b) for (a,b),n in ec.items() if n==1]
        if not border:
            continue
        report["depth_candidates"]+=1
        # A geometric seam shared with the original face is not evidence of
        # a residual mouth sheet. Preserve it even across later lip motion.
        matches=False
        for a,b in border:
            for u,v in seams:
                if ((np.linalg.norm(p[a]-u)<=tolerance and np.linalg.norm(p[b]-v)<=tolerance)
                    or (np.linalg.norm(p[a]-v)<=tolerance and np.linalg.norm(p[b]-u)<=tolerance)):
                    matches=True
                    break
            if matches: break
        if matches:
            report["seam_protected"]+=1
            report["seam_vertex_indices"].extend(ids)
            continue
        # Face centers catch a broad low-poly surface even if just a few
        # vertices touch the rim. Require strong occlusion evidence, with
        # no substantial protrusion ahead of the original envelope.
        centers=np.array([p[list(f)].mean(0) for f in fs])
        samples=np.concatenate((q,centers))
        depth=_front_depth(reference["triangles"],samples)-samples[:,1]
        good=np.isfinite(depth)
        if (good.mean()<.92 or
            np.count_nonzero(good & (depth>=recess)) < .82*len(samples) or
            np.count_nonzero(good & (depth<-.003*h)) > .03*len(samples)):
            report["depth_rejected"]+=1
            continue
        accepted.append(ids)
        report["islands"]+=1;report["vertices"]+=len(ids);report["faces"]+=len(fs)
    return accepted,report
