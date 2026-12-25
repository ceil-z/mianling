"""Multi-jaw anti-clip corridor for the baked tongueOut shape key (pure NumPy, no bpy).

`AI_Tongue` moves as the linear blend of `Basis + jawOpen * jaw_d + tongueOut * to_d`
(plus the mid-protrusion corrective `ai_tongue_arc`). The original 3.2.x solver chose the
tongueOut Z delta inside the open-mouth corridor at jawOpen=0.65 only, so the same key could
still pierce the upper incisors at low jawOpen and the lower teeth / mouth floor at high jawOpen.

This module keeps the exact corridor construction of the single-point solver but evaluates it
at several jawOpen samples (0.35 / 0.50 / 0.65 / 0.80 / 1.00) and trims the tongueOut Z delta so
every sampled jaw stays inside the corridor. Vertices behind the teeth (`over_w <= 0.25`,
i.e. the tongue root inside the mouth) are not constrained, matching the single-point solver.
"""
from __future__ import annotations

import numpy as np

JAW_SAMPLES = (0.35, 0.50, 0.65, 0.80, 1.00)
REF_JAW = 0.65


def smoothstep(edge0, edge1, x):
    x = np.asarray(x, dtype=float)
    span = np.maximum(np.asarray(edge1, dtype=float) - np.asarray(edge0, dtype=float), 1e-6)
    t = np.clip((x - edge0) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


class LinearTongueCorridor:
    """Open-mouth corridor [floor(w), ceil(w)] as a function of jawOpen w.

    Teeth bounds interpolate linearly between rest (w=0) and jawOpen=1.0 values measured from
    the live tooth meshes (same assumption as the 3.2.x solver). Lip bounds come from
    `up_lip_at(w)` / `lo_lip_at(w)` measured from the main mesh's jawOpen key.
    """

    def __init__(self, *, mouth_width, lip_outer_fwd, ut_bite_z,
                 lt_bite_rest, lt_bite_jaw, lt_back_rest, lt_back_jaw,
                 lt_front_rest, lt_front_jaw, tg_len, up_lip_at, lo_lip_at):
        self.mouth_w = float(mouth_width)
        self.lip_outer_fwd = float(lip_outer_fwd)
        self.ut_bite_z = float(ut_bite_z)
        self.lt_bite_rest = float(lt_bite_rest)
        self.lt_bite_jaw = float(lt_bite_jaw)
        self.lt_back_rest = float(lt_back_rest)
        self.lt_back_jaw = float(lt_back_jaw)
        self.lt_front_rest = float(lt_front_rest)
        self.lt_front_jaw = float(lt_front_jaw)
        self.tg_len = float(tg_len)
        self.up_lip_at = up_lip_at
        self.lo_lip_at = lo_lip_at
        self.floor_margin = max(0.0011, 0.020 * self.mouth_w)
        self.lip_floor_margin = max(0.0009, 0.018 * self.mouth_w)
        self.ceil_margin = max(0.0009, 0.018 * self.mouth_w)

    def teeth_bite(self, w):
        return self.lt_bite_rest + w * (self.lt_bite_jaw - self.lt_bite_rest)

    def teeth_back(self, w):
        return self.lt_back_rest + w * (self.lt_back_jaw - self.lt_back_rest)

    def teeth_front(self, w):
        return self.lt_front_rest + w * (self.lt_front_jaw - self.lt_front_rest)

    def bounds(self, w, new_fwd):
        """Return (floor, ceil, over_w) arrays for forward-positive tongue positions."""
        new_fwd = np.asarray(new_fwd, dtype=float)
        lt_back = self.teeth_back(w)
        lt_front = self.teeth_front(w)
        lt_bite = self.teeth_bite(w)
        ramp_end = lt_back - 0.0005
        ramp_start = ramp_end - max(0.007, 0.24 * self.tg_len)
        over_w = smoothstep(ramp_start, ramp_end, new_fwd)
        past_teeth_w = smoothstep(
            lt_front + 0.0016,
            max(lt_front + 0.0055, self.lip_outer_fwd + 0.0025),
            new_fwd,
        )
        z_floor_teeth = lt_bite + self.floor_margin
        z_floor_lip = min(z_floor_teeth, float(self.lo_lip_at(w)) + self.lip_floor_margin)
        z_floor = z_floor_teeth * (1.0 - past_teeth_w) + z_floor_lip * past_teeth_w
        raw_ceil = min(float(self.up_lip_at(w)), self.ut_bite_z) - self.ceil_margin
        z_ceil = np.maximum(raw_ceil, z_floor + 0.0018)
        return z_floor, z_ceil, over_w


def solve_multi_jaw_to_dz(*, basis_z, jaw_dz, to_dz_target, new_fwd, cur_half_h, corridor,
                          samples=JAW_SAMPLES):
    """Trim each vertex's tongueOut Z delta so all sampled jaws stay inside the corridor.

    z(w) = basis_z + w * jaw_dz + to_dz. For every sampled jaw whose `over_w > 0.25` the vertex
    must satisfy floor(w) + h(w) <= z(w) <= ceil(w) - h(w), where h(w) is the same thickness
    scaling the single-point solver uses. Unconstrained vertices keep `to_dz_target`.
    """
    basis_z = np.asarray(basis_z, dtype=float)
    jaw_dz = np.asarray(jaw_dz, dtype=float)
    to_dz_target = np.asarray(to_dz_target, dtype=float)
    new_fwd = np.asarray(new_fwd, dtype=float)
    cur_half_h = np.maximum(np.asarray(cur_half_h, dtype=float), 0.0005)
    n = basis_z.shape[0]
    info = {'samples': [float(w) for w in samples], 'conflicts': 0, 'infeasible': 0,
            'trimmed': 0, 'max_trim_mm': 0.0}
    if n == 0 or not samples:
        return to_dz_target.copy(), info

    L0 = np.full(n, -np.inf)
    U0 = np.full(n, np.inf)
    rows = []
    for w in samples:
        w = float(w)
        floor, ceil, over_w = corridor.bounds(w, new_fwd)
        thick_scale = np.clip((ceil - floor) * 0.84 / (2.0 * cur_half_h), 0.42, 1.0)
        eff_scale = (1.0 - over_w) + over_w * thick_scale
        h = cur_half_h * eff_scale
        base = basis_z + w * jaw_dz
        mask = over_w > 0.25
        rows.append((floor, ceil, base, h, mask))
        L0 = np.where(mask, np.maximum(L0, floor - base), L0)
        U0 = np.where(mask, np.minimum(U0, ceil - base), U0)

    constrained = np.isfinite(L0) & np.isfinite(U0)
    room = np.where(constrained, U0 - L0, 0.0)
    infeasible = constrained & (room < 0.0)
    h_cap = np.where(constrained, 0.5 * np.maximum(room, 0.0), np.inf)
    low = np.full(n, -np.inf)
    high = np.full(n, np.inf)
    for floor, ceil, base, h, mask in rows:
        h_use = np.minimum(h, h_cap)
        low = np.where(mask, np.maximum(low, floor + h_use - base), low)
        high = np.where(mask, np.minimum(high, ceil - h_use - base), high)
    conflict = constrained & (low > high)
    to_dz = np.clip(to_dz_target, low, high)
    if conflict.any():
        to_dz[conflict] = 0.5 * (low[conflict] + high[conflict])
    delta = to_dz - to_dz_target
    info.update({
        'conflicts': int(conflict.sum()),
        'infeasible': int(infeasible.sum()),
        'trimmed': int((np.abs(delta) > 1e-7).sum()),
        'max_trim_mm': float(np.max(np.abs(delta)) * 1000.0),
        'constrained': int(constrained.sum()),
    })
    return to_dz, info


def corridor_violations(*, basis_z, jaw_dz, to_dz, new_fwd, cur_half_h, corridor, samples=JAW_SAMPLES):
    """Measure how many vertices leave the corridor at each sampled jaw (for diagnostics/tests).

    Returns {w: {'over': n, 'under': n, 'max_over_mm': float, 'max_under_mm': float}}.
    A vertex counts only where `over_w > 0.25`; h(w) uses the same thickness scaling as the solver.
    """
    basis_z = np.asarray(basis_z, dtype=float)
    jaw_dz = np.asarray(jaw_dz, dtype=float)
    to_dz = np.asarray(to_dz, dtype=float)
    new_fwd = np.asarray(new_fwd, dtype=float)
    cur_half_h = np.maximum(np.asarray(cur_half_h, dtype=float), 0.0005)
    out = {}
    for w in samples:
        w = float(w)
        floor, ceil, over_w = corridor.bounds(w, new_fwd)
        thick_scale = np.clip((ceil - floor) * 0.84 / (2.0 * cur_half_h), 0.42, 1.0)
        h = cur_half_h * ((1.0 - over_w) + over_w * thick_scale)
        z = basis_z + w * jaw_dz + to_dz
        mask = over_w > 0.25
        over = np.maximum(z - (ceil - h), 0.0) * mask
        under = np.maximum((floor + h) - z, 0.0) * mask
        out[w] = {
            'over': int((over > 1e-7).sum()),
            'under': int((under > 1e-7).sum()),
            'max_over_mm': float(over.max() * 1000.0) if len(over) else 0.0,
            'max_under_mm': float(under.max() * 1000.0) if len(under) else 0.0,
        }
    return out
