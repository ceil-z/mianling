"""Optional dental/tongue profiles. Default geometry is never altered."""
from __future__ import annotations
import math
import numpy as np

def tooth_variant(slices,style,is_upper,tooth_type,strength):
    """Keep the root ring fixed. Extend and taper the bite end of selected crowns."""
    is_fang=(tooth_type==2 and (style=="both_fangs" or
              (style=="upper_fangs" and is_upper) or (style=="lower_fangs" and not is_upper)))
    pointed=style=="pointed"
    if not is_fang and not pointed:return None
    strength=max(0.,min(1.,float(strength)))
    if strength<=1e-6:return None
    extension=(.62 if is_fang else .22)*strength
    result=[]
    for z,w,t,c in slices:
        fade=max(0.,1.-z/.68)
        weight=strength*fade**1.25
        result.append((z-extension*fade**1.35,
                       w*(1.-weight)+(.10 if is_fang else .22)*weight,
                       t*(1.-weight)+(.12 if is_fang else .23)*weight,
                       c-.20*weight))
    return result

def tongue_factors(t,style,width_ratio=1.,thickness=1.):
    # Preserve one continuous tongue and its root. Never create a second tip.
    fade=min(1.,max(0.,t/.20))
    w=1.+(float(width_ratio)-1.)*fade
    if style=="tapered":w*=1.-.36*max(0.,(t-.24)/.76)**1.2
    elif style=="broad":w*=1.+.055*math.sin(math.pi*t)**2
    thick=1.+(float(thickness)-1.)*fade
    return max(.35,w),max(.55,thick)

def capture_proposal(bm,delta_by_vert,proposals,name):
    if proposals is None or not delta_by_vert:return
    bm.verts.index_update()
    base=np.zeros((len(bm.verts),3),float)
    delta=np.zeros_like(base)
    for v in bm.verts:
        base[v.index]=tuple(v.co)
    for v,d in delta_by_vert.items():
        delta[v.index]=tuple(d)
    if not np.isfinite(base).all() or not np.isfinite(delta).all():
        raise ValueError("Nonfinite oral proposal")
    if np.max(np.abs(delta))>1e-10:
        proposals[name]=(base,delta)

def _triangles(mesh,skip_material=None):
    mesh.calc_loop_triangles()
    return np.asarray([tuple(t.vertices) for t in mesh.loop_triangles
                       if skip_material is None or t.material_index!=skip_material],dtype=int).reshape(-1,3)

def _area(p,tris):
    return np.linalg.norm(np.cross(p[tris[:,1]]-p[tris[:,0]],p[tris[:,2]]-p[tris[:,0]]),axis=1)

def apply_guarded_profiles(main,assets,proposals,mucosa_slot,pivot,angle,forward,head_h,*,fallback_proposals=None):
    """Compare new triangle-overlap pairs in the rest + measured jaw proxy.

    This is a pre-bind geometric screening, not a guarantee of live mocap
    clearance. Existing contacts are not counted as newly introduced contacts.
    No geometry or Blender state is changed until a candidate has passed.
    """
    if not proposals:return {"status":"default","applied":{},"rejected":{}}
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from .jaw_geometry import rotate_jaw
    applied={};rejected={};details={};selected={};accepted_local={}
    fallback_proposals=fallback_proposals or {}
    try:
        parts={o.name:o for o in assets}
        pts={};tris={};local={};world={};deltas={};alternatives={}
        for n,o in parts.items():
            q=np.asarray([tuple(v.co) for v in o.data.vertices],float)
            mat=np.asarray(o.matrix_world,dtype=float)
            local[n]=q;world[n]=mat
            pts[n]=q@mat[:3,:3].T+mat[:3,3];pts[n][:,1]*=forward
            tris[n]=_triangles(o.data)
            if n in proposals:
                expected,d=proposals[n]
                if expected.shape!=q.shape or not np.allclose(expected,q,rtol=0,atol=max(1e-7,1e-6*head_h)):
                    rejected[n]="BMesh index correspondence not confirmed";continue
                dd=d@mat[:3,:3].T;dd[:,1]*=forward
                deltas[n]=dd
                if n in fallback_proposals:
                    fb_base,fb_delta=fallback_proposals[n]
                    if (fb_base.shape==q.shape and fb_delta.shape==q.shape and
                        np.isfinite(fb_delta).all() and
                        np.allclose(fb_base,q,rtol=0,atol=max(1e-7,1e-6*head_h))):
                        fb_world=fb_delta@mat[:3,:3].T
                        fb_world[:,1]*=forward
                        alternatives[n]=(fb_world,fb_delta)
        skin=np.asarray([tuple(main.matrix_world@v.co) for v in main.data.vertices],float)
        skin[:,1]*=forward
        skin_tri=_triangles(main.data,mucosa_slot)
        attr=main.data.attributes.get("afp_jaw_weight")
        if attr is None or len(attr.data)!=len(skin):
            raise ValueError("Missing measured jaw weights")
        weights=np.asarray([x.value for x in attr.data],float)
        if not np.isfinite(weights).all() or not len(skin_tri):
            raise ValueError("Invalid skin contact geometry")
        if any(not len(t) for t in tris.values()):raise ValueError("Empty oral triangles")
        poses=(0.,.25,.5,.75,1.)
        def tree(q,t):
            return BVHTree.FromPolygons(q.tolist(),t.tolist(),all_triangles=True,epsilon=0.)
        skin_full=rotate_jaw(skin,pivot,angle,weights)
        skin_trees={w:tree(skin+w*(skin_full-skin),skin_tri) for w in poses}
        keys=list(parts)
        def collisions(arr):
            full={n:(p if n=="AI_Upper_Teeth" else rotate_jaw(p,pivot,angle))
                  for n,p in arr.items()}
            result={}
            for w in poses:
                trees={n:tree(arr[n]+w*(full[n]-arr[n]),tris[n]) for n in keys}
                for i,n in enumerate(keys):
                    result[(w,n,"skin")]=set(trees[n].overlap(skin_trees[w]))
                    for m in keys[i+1:]:result[(w,n,m)]=set(trees[n].overlap(trees[m]))
            return result
        baseline=collisions(pts)
        current={n:p.copy() for n,p in pts.items()}
        for n,dd in deltas.items():
            if not np.max(np.abs(dd))>1e-10:continue
            ref_area=_area(pts[n],tris[n]);valid=ref_area>max(1e-18,head_h**2*1e-10)
            trials=[]
            variants=[("primary",dd,proposals[n][1])]
            if n in alternatives:
                fb_world,fb_local=alternatives[n]
                variants.append(("legacy_fallback",fb_world,fb_local))
            for label,world_delta,local_delta in variants:
                for scale in (1.,.7,.4,.2):
                    proposed=pts[n]+scale*world_delta
                    areas=_area(proposed,tris[n])
                    if not np.isfinite(proposed).all() or np.any(areas[valid]<ref_area[valid]*.09):
                        trials.append({"profile":label,"strength":scale,"reason":"degenerate crown/tongue triangles"});continue
                    test=dict(current);test[n]=proposed
                    overlaps=collisions(test)
                    added=sum(len(pairs-baseline[k]) for k,pairs in overlaps.items())
                    trials.append({"profile":label,"strength":scale,"new_pairs":added})
                    if added==0:
                        current[n]=proposed;applied[n]=scale;selected[n]=label
                        accepted_local[n]=local_delta
                        break
                if n in applied:break
            details[n]=trials
            if n not in applied:rejected[n]="New overlap pairs or invalid local triangles"
        # Commit only after all candidate comparisons. Leave default vertices on rejection.
        committed=[]
        try:
            for n,scale in applied.items():
                o=parts[n];q=local[n]+scale*accepted_local[n]
                committed.append(n)
                for v,co in zip(o.data.vertices,q):v.co=Vector(co.tolist())
                o.data.update()
        except Exception:
            for n in committed:
                o=parts[n]
                for v,co in zip(o.data.vertices,local[n]):v.co=Vector(co.tolist())
                o.data.update()
            raise
    except Exception as exc:
        return {"status":"skipped","applied":{},"rejected":{n:str(exc) for n in proposals}}
    return {"status":"candidate_applied" if applied else "default_retained",
            "applied":applied,"rejected":rejected,"trials":details,"selected_profile":selected,
            "scope":"Rest + 25/50/75/100% measured jaw proxy, outer skin and oral asset overlap pairs; not live Faceit validation"}
