"""Pure-Python naming/anatomy rules shared by generic (humanoid and non-humanoid) handling.

Kept free of bpy/bmesh imports so the rules are unit-testable outside Blender.
"""
from __future__ import annotations

import math
import re
from typing import Iterable, Optional, Tuple


def split_lr_side_name(name: str) -> Tuple[int, str]:
    """Split a bone/object name into (side_sign, base): +1=left, -1=right, 0=unsided.

    Handles Left*/Right* substrings, *.l/*.r suffixes, _l/_r, and l_*/r_* prefixes.
    """
    n = str(name).lower()
    m = re.search(r"(left|right)", n)
    if m:
        return (1 if m.group(1) == "left" else -1), n[:m.start()] + n[m.end():]
    m = re.search(r"[._:\-\s]([lr])$", n)
    if m:
        return (1 if m.group(1) == "l" else -1), n[:m.start()]
    m = re.match(r"^([lr])[._:\-\s](.+)$", n)
    if m:
        return (1 if m.group(1) == "l" else -1), m.group(2)
    return 0, n


def pick_lr_bone_pair(
    named_xy: Iterable[Tuple[str, float, float]],
) -> Optional[Tuple[Tuple[str, float, float], Tuple[str, float, float], float]]:
    """Pick the mirrored L/R bone pair with the widest horizontal (X/Y) separation."""
    groups = {}
    for name, x, y in named_xy:
        sgn, base = split_lr_side_name(name)
        if sgn == 0:
            continue
        groups.setdefault(base, {})[sgn] = (str(name), float(x), float(y))
    best = None
    best_sep = 0.0
    for sides in groups.values():
        if 1 in sides and -1 in sides:
            lp, rp = sides[1], sides[-1]
            sep = math.hypot(lp[1] - rp[1], lp[2] - rp[2])
            if sep > best_sep:
                best_sep = sep
                best = (lp, rp, sep)
    if best is None or best_sep <= 1e-9:
        return None
    return best


def mouth_loop_max_x_span(head_w: float, mouth_w: Optional[float] = None) -> float:
    """Allowed horizontal span for a valid lip boundary loop.

    Wide animal mouths (frog/toad/beak) can approach the full head width, so the cap
    follows the measured mouth width instead of rejecting them with the human 0.72*head_w rule.
    """
    if mouth_w and mouth_w > 0.0:
        return max(0.72 * head_w, 1.12 * mouth_w)
    return 0.72 * head_w


def hinge_axis_should_use_gaze(
    gaze_y: float, forward_sign: float, threshold: float = 0.65
) -> bool:
    """True only when the gaze axis points strongly forward (safe for the eyelid hinge frame)."""
    return (float(gaze_y) * float(forward_sign)) > float(threshold)
