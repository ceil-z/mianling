"""Pure geometric kernel: recover a collapsed internal mouth fan, and a measured jaw rotation.
No Blender dependency. Coordinates use (lateral, forward, up) in a common rest frame.
"""
from collections import defaultdict
import heapq
import math
import numpy as np


def _edge(a, b):
    return (min(a, b), max(a, b))


def topology(faces, n):
    incident = [[] for _ in range(n)]
    edges = defaultdict(list)
    neighbors = [set() for _ in range(n)]
    for j, f in enumerate(faces):
        for i, a in enumerate(f):
            b = f[(i+1) % len(f)]
            incident[a].append(j)
            edges[_edge(a, b)].append(j)
            neighbors[a].add(b); neighbors[b].add(a)
    return incident, edges, neighbors


def split_ring(points, ring, neighbors, excluded=()):
    """Split a *closed ordered* rim, using neighboring exterior surface to tell sides apart."""
    p = np.asarray(points, dtype=float)
    r = list(ring); n = len(r)
    if n < 6 or len(set(r)) != n:
        raise ValueError('唇缘不是有效的闭合双链')
    left = min(range(n), key=lambda i:p[r[i],0]); right = max(range(n), key=lambda i:p[r[i],0])
    if left == right: raise ValueError('唇缘没有横向跨度')
    def chain(a,b):
        return [r[(a+j)%n] for j in range(1,(b-a)%n)]
    a,b = chain(left,right),chain(right,left)
    if min(len(a),len(b)) < 2: raise ValueError('上下唇链不足')
    blocked=set(r)|set(excluded)
    def z_score(c):
        q=[float(p[j,2]) for i in c for j in neighbors[i] if j not in blocked]
        return float(np.median(q or p[c,2]))
    za,zb=z_score(a),z_score(b)
    return (a,b,[r[left],r[right]],za-zb) if za>=zb else (b,a,[r[left],r[right]],zb-za)


def collapsed_fan(points, faces, cx, mouth_z, lip_f, head_h, head_w, head_d, mouth_w):
    """Detect a nearly horizontal, recessed triangle fan surrounded by intact outer skin.
    A fan cap is only accepted if removal leaves a simple manifold rim and exterior rings
    show distinct upper/lower lips. Eyes/ear caps and unrelated flat triangles are rejected.
    """
    p=np.asarray(points,dtype=float)
    if min(head_h,head_w,head_d,mouth_w)<=0: return None
    inc,edges,adj=topology(faces,len(p)); candidates=[]
    for a, ids in enumerate(inc):
        if not 8<=len(ids)<=96 or not all(len(faces[i])==3 for i in ids): continue
        if abs(p[a,0]-cx)>0.18*head_w or abs(p[a,2]-mouth_z)>0.20*head_h: continue
        ring_adj=defaultdict(list); ok=True
        for i in ids:
            u,v=[x for x in faces[i] if x!=a]
            if len(edges[_edge(u,v)])!=2 or len(edges[_edge(a,u)])!=2 or len(edges[_edge(a,v)])!=2:
                ok=False; break
            ring_adj[u].append(v);ring_adj[v].append(u)
        if not ok or any(len(set(q))!=2 for q in ring_adj.values()):continue
        start=min(ring_adj);ring=[start]
        while len(ring)<len(ring_adj):
            nxt=[i for i in ring_adj[ring[-1]] if i not in ring]
            if not nxt:break
            ring.append(nxt[0])
        if len(ring)!=len(ring_adj) or start not in ring_adj[ring[-1]]:continue
        r=p[ring]; span=np.ptp(r,axis=0); mean=r.mean(0)
        if not max(.34*mouth_w,.13*head_w)<=span[0]<=min(1.7*mouth_w,.76*head_w):continue
        if span[2]>.055*head_h or span[2]>.23*span[0] or span[1]<.15*span[0]:continue
        if abs(mean[0]-cx)>.13*head_w or abs(mean[2]-mouth_z)>.16*head_h:continue
        if r[:,1].max()<lip_f-.22*head_d or p[a,1]>mean[1]-.08*span[1]:continue
        try: upper,lower,corners,contrast=split_ring(p,ring,adj,[a])
        except ValueError:continue
        if contrast<.010*head_h:continue
        score=abs(mean[2]-mouth_z)/head_h+abs(mean[0]-cx)/head_w
        candidates.append((score,dict(apex=a,faces=ids,ring=ring,upper=upper,lower=lower,corners=corners,contrast=contrast)))
    candidates.sort(key=lambda x:x[0])
    if len(candidates)>1 and candidates[1][0]-candidates[0][0]<.035:return None
    return candidates[0][1] if candidates else None


def smooth(x):
    x=np.clip(x,0,1);return x*x*(3-2*x)


def jaw_weights(points, faces, upper, lower, corners, cx, chin, mouth_z, head_h, head_d, lip_f):
    """Local geodesic lower-lip influence, restricted to lower face; no body/bone mutation."""
    p=np.asarray(points,dtype=float); upper=set(upper); lower=set(lower); corners=set(corners)
    if not upper or not lower or upper&lower or (upper|lower)&corners:raise ValueError('上下唇没有独立顶点')
    rim=p[list(upper|lower|corners)]; half=max(np.ptp(rim[:,0])/2,1e-9)
    low_z=min(chin,mouth_z-.12*head_h)-.08*head_h
    back=min(rim[:,1])-.36*head_d
    mask=(p[:,2]>=low_z)&(p[:,2]<=mouth_z+.05*head_h)&(p[:,1]>=back)&(abs(p[:,0]-cx)<=1.65*half)
    _,_,adj=topology(faces,len(p))
    def dist(src,allowed):
        d=np.full(len(p),np.inf); q=[]
        for i in src:d[i]=0;heapq.heappush(q,(0,i))
        while q:
            z,i=heapq.heappop(q)
            if z!=d[i] or z>1.2*head_h:continue
            for j in adj[i]:
                if not allowed[j]:continue
                nz=z+max(np.linalg.norm(p[i]-p[j]),1e-8)
                if nz<d[j]:d[j]=nz;heapq.heappush(q,(nz,j))
        return d
    dl=dist(lower,mask); du=dist(upper|corners,mask)
    finite=np.isfinite(dl); ratio=np.zeros(len(p)); both=finite&np.isfinite(du)
    ratio[both]=du[both]/np.maximum(dl[both]+du[both],1e-9);ratio[finite&~np.isfinite(du)]=1
    w=smooth((ratio-.38)/.42)*smooth(1-dl/(.48*head_h))
    w*=smooth((p[:,2]-low_z)/(.09*head_h))*smooth((p[:,1]-back)/(.18*head_d))
    w*=smooth((1.65*half-abs(p[:,0]-cx))/(.65*half));w[~mask]=0
    for i in lower:w[i]=float(smooth((1.03-abs(p[i,0]-cx)/half)/.72))
    for i in upper|corners:w[i]=0
    return _anatomical_jaw_weights(p,w,adj,upper,lower,corners,mask,cx,half,mouth_z,head_h)


def _anatomical_jaw_weights(p,w,adj,upper,lower,corners,mask,cx,half,mouth_z,head_h):
    """3.2.5: monotonic jaw weights (no lower-lip fold-over on jawOpen).

    Below the lip line the weight starts at the lip-line taper (identical to the lower rim
    profile, 0 at the corners) and rises to 1 toward the chin; beyond the corners the jaw
    boundary runs diagonally down to the jaw angle. Upper lip and corners stay 0. A short
    relaxation removes any remaining kinks, but never reaches vertices above the lip line.
    """
    w=np.array(w,dtype=float)
    low=np.array(sorted(lower),dtype=int)
    if len(low)<2:return w
    order=np.argsort(p[low,0]); lx=p[low][order,0]; lz=p[low][order,2]
    cz=float(np.mean([p[i,2] for i in corners])) if corners else float(np.median(lz))
    ax=np.abs(p[:,0]-cx)
    z_line=np.interp(p[:,0],lx,lz,left=cz,right=cz)
    taper=smooth((1.03-ax/half)/.72)
    rise=smooth((z_line-p[:,2])/(.10*head_h))
    inner=np.where(p[:,2]<=z_line,taper+(1-taper)*rise,0.0)
    z_b=cz-1.0*(ax-half)
    outer=smooth((z_b-p[:,2])/(.10*head_h))*smooth((1.65*half-ax)/(.65*half))
    geo=np.where(ax<=half,inner,outer)
    geo=np.where(mask,geo,0.0)
    fixed=np.zeros(len(p),dtype=bool); fixed[list(upper|corners)]=True; fixed[low]=True
    out=np.where(fixed,w,geo)
    # 3.2.6: vertices one edge from a rim vertex (inner-lip groove/pocket walls behind the parting
    # line and the first outer skin ring) follow the rim vertices they are attached to. Without
    # this, upper-lip skin and pocket walls sat at intermediate weights and got stretched as skin
    # sheets across the mouth opening while jawOpen played.
    rim_w={int(i):float(out[i]) for i in list(upper)+list(low)+list(corners)}
    near_rim=np.zeros(len(p),dtype=bool)
    for i in range(len(p)):
        if fixed[i] or not mask[i]:continue
        rn=[rim_w[j] for j in adj[i] if j in rim_w]
        if rn:
            near_rim[i]=True
            out[i]=sum(rn)/len(rn)
    # Near the commissures the lower lip line relaxes with the lip body (gentle gradient,
    # no fold); the corners themselves, the upper lip and the rim-snapped ring stay pinned.
    corner_zone=(ax>.55*half)&(ax<1.35*half)&(np.abs(p[:,2]-cz)<.09*head_h)
    below=p[:,2]<=z_line+1e-9
    relax_fixed=fixed|near_rim; relax_fixed[low[corner_zone[low]]]=False
    # 3.2.7: near-rim snapped pocket verts at the commissure used to stay pinned at the snapped
    # weight while their outer neighbours relaxed, tearing the corner skin into flaps on jawOpen.
    # Let them relax with the rest of the corner zone.
    relax_fixed[near_rim&corner_zone&below]=False
    free=np.flatnonzero(mask&~relax_fixed&below)
    nbrs=[np.fromiter([j for j in adj[i] if below[j]],dtype=int) for i in free]
    in_corner=corner_zone[free]
    for it in range(12):
        new=out.copy()
        for i,nb,cz_ in zip(free,nbrs,in_corner):
            if len(nb) and (cz_ or it<4):new[i]=.5*out[i]+.5*float(out[nb].mean())
        out=new
    return np.clip(out,0,1)


def _consistent_lower_lip(p,w,adj,upper,lower,corners,mask,dl,head_h):
    """3.2.5: the lower lip body must move at least as much as the lip line above it.

    The lip-line weights come from a width profile, the body weights from a geodesic ratio;
    near the corners these disagreed (line 1.0, body 0.3), so on jawOpen the lip line slid
    under the lip body and the lower lip folded over. Floor the body by the nearest lip-line
    weight, then relax the weights over the mesh (lip line, upper lip and corners fixed).
    """
    w=np.array(w,dtype=float)
    low=np.array(sorted(lower),dtype=int)
    if len(low)==0:return w
    fixed=np.zeros(len(p),dtype=bool); fixed[list(upper|corners)]=True; fixed[low]=True
    near=mask&~fixed&np.isfinite(dl)&(dl<.07*head_h)
    idx=np.flatnonzero(near)
    if len(idx):
        d=np.linalg.norm(p[idx][:,None,:]-p[low][None,:,:],axis=2)
        k=np.argmin(d,axis=1)
        below=p[idx,2]<=p[low[k],2]+.004*head_h
        fade=1-smooth((dl[idx]-.035*head_h)/(.035*head_h))
        floor=w[low[k]]*fade
        w[idx]=np.where(below,np.maximum(w[idx],floor),w[idx])
    free=np.flatnonzero(mask&~fixed)
    nbrs=[np.fromiter(adj[i],dtype=int) if len(adj[i]) else np.zeros(0,int) for i in free]
    for _ in range(8):
        new=w.copy()
        for i,nb in zip(free,nbrs):
            if len(nb):new[i]=.5*w[i]+.5*float(w[nb].mean())
        w=new
    return np.clip(w,0,1)


def rotate_jaw(points, pivot, angle, weights=1.):
    p=np.asarray(points,dtype=float); d=p-np.asarray(pivot); co=math.cos(angle);si=math.sin(angle)
    target=p.copy();target[:,1]=pivot[1]+co*d[:,1]+si*d[:,2];target[:,2]=pivot[2]-si*d[:,1]+co*d[:,2]
    w=np.asarray(weights);return p+(target-p)*(w if w.ndim==0 else w[:,None])


def lip_gap(points, upper, lower, cx):
    p=np.asarray(points,dtype=float)
    # Match homologous central portions by lateral position, not vertex ordering or nearest 3D distance.
    u=p[list(upper)]; l=p[list(lower)]; span=max(np.ptp(np.concatenate([u[:,0],l[:,0]])),1e-9)
    def middle(q):
        s=q[np.abs(q[:,0]-cx)<.24*span]
        return s if len(s) else q[np.argsort(abs(q[:,0]-cx))[:2]]
    return float(np.median(middle(u)[:,2])-np.median(middle(l)[:,2]))


def solve_jaw(points, weights, upper, lower, corners, cx, mouth_z, head_h, head_d):
    p=np.asarray(points,dtype=float); rim=p[list(set(upper)|set(lower)|set(corners))]
    # Hinge behind the posterior lip corners, higher than the bite line. All assets use this same transform.
    pivot=np.array([cx,min(rim[:,1])-.23*head_d,mouth_z+.18*head_h]); base=lip_gap(p,upper,lower,cx)
    for degrees in (18,20,22,24,26,28,30,32,34,36):
        angle=math.radians(degrees); q=rotate_jaw(p,pivot,angle,weights); gain=lip_gap(q,upper,lower,cx)-base
        if gain>=.105*head_h:break
    if gain<.065*head_h:raise ValueError('真实下唇开口增量不足，停止绑定；请核对唇缘')
    return q,pivot,angle,base,gain


def deformation_damage(p0, p1, faces, region):
    """Triangle damage of a deformation restricted to faces touching `region` vertices.

    Returns {"flipped": count of faces whose normal reverses, "max_stretch": largest edge
    length ratio, "faces": faces checked}. Used to reject torn jawOpen bakes.
    """
    import numpy as _np
    P0 = _np.asarray(p0, dtype=float)
    P1 = _np.asarray(p1, dtype=float)
    reg = set(int(i) for i in region)
    tris = []
    for f in faces:
        if any(int(v) in reg for v in f):
            for k in range(1, len(f) - 1):
                tris.append((f[0], f[k], f[k + 1]))
    if not tris:
        return {"flipped": 0, "max_stretch": 1.0, "faces": 0}
    T = _np.asarray(tris, dtype=int)
    n0 = _np.cross(P0[T[:, 1]] - P0[T[:, 0]], P0[T[:, 2]] - P0[T[:, 0]])
    n1 = _np.cross(P1[T[:, 1]] - P1[T[:, 0]], P1[T[:, 2]] - P1[T[:, 0]])
    a0 = _np.linalg.norm(n0, axis=1)
    a1 = _np.linalg.norm(n1, axis=1)
    ok = (a0 > 1e-14) & (a1 > 1e-14)
    cos = _np.einsum("ij,ij->i", n0[ok], n1[ok]) / (a0[ok] * a1[ok])
    flipped = int((cos < -0.2).sum())
    E = _np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    l0 = _np.linalg.norm(P0[E[:, 0]] - P0[E[:, 1]], axis=1)
    l1 = _np.linalg.norm(P1[E[:, 0]] - P1[E[:, 1]], axis=1)
    good = l0 > 1e-7
    ratio = l1[good] / l0[good]
    return {"flipped": flipped, "max_stretch": float(ratio.max()) if ratio.size else 1.0, "faces": int(len(T))}
