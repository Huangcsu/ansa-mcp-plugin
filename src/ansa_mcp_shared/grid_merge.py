"""Common GRID coincidence rule for review and native execution."""

import math


def coincident_grid(left, right):
    """Allow only roundoff from native sweeps, independently on each axis."""
    return len(left) == len(right) == 3 and all(
        type(a) in (float, int) and type(b) in (float, int)
        and math.isfinite(a) and math.isfinite(b)
        and abs(a - b) <= 4 * min(math.ulp(a), math.ulp(b))
        for a, b in zip(left, right)
    )
