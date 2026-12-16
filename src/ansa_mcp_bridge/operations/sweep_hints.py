"""Axis-aligned sweep hints from native boundary incidence, never a CAD certificate."""

from collections import Counter
import math


def _chain(ids, ends, positions, axis, lengths):
    degrees = Counter(v for e in ids for v in ends[e])
    tips = [v for v, n in degrees.items() if n == 1]
    if len(tips) != 2 or any(n > 2 for n in degrees.values()):
        return None
    points = sorted(tuple(x for k, x in enumerate(positions[v]) if k != axis) for v in tips)
    length = sum(lengths[e] for e in ids)
    if len(ids) > 1 and not math.isclose(math.dist(*points), length, rel_tol=1e-6, abs_tol=1e-6):
        return None
    return points, length


def _rim(faces, edges):
    incidence = Counter(e for f in faces for e in edges[f])
    return {e for e, n in incidence.items() if n == 1}


def _connected(ids, items):
    pending = set(ids)
    reached = set(items[pending.pop()])
    while pending:
        next_ids = {i for i in pending if items[i] & reached}
        if not next_ids:
            return False
        pending -= next_ids
        for i in next_ids:
            reached.update(items[i])
    return True


def _ring(ids, ends):
    return bool(ids) and (len(ids) == 1 and len(ends[next(iter(ids))]) == 1 or
                          all(len(ends[e]) == 2 for e in ids) and _connected(ids, ends)
                          and set(Counter(v for e in ids for v in ends[e]).values()) == {2})


def _candidate(axis, faces, edges, ends, positions, lengths, segments):
    incidence = Counter(e for f in faces for e in edges[f])
    levels = {v: positions[v][axis] for e in incidence for v in ends[e]}
    low, high = min(levels.values()), max(levels.values())
    if high - low <= 1e-6 or any(min(t-low, high-t) > 1e-6 for t in levels.values()):
        return
    level = {v: int(t-low > 1e-6) for v, t in levels.items()}
    layers = {e: {level[v] for v in ends[e]} for e in incidence}
    caps = [sorted(f for f in faces if all(layers[e] == {i} for e in edges[f])) for i in (0, 1)]
    sides = sorted(set(faces).difference(*caps))
    if not sides or not all(c and _connected(c, edges) for c in caps):
        return
    rims = [_rim(c, edges) for c in caps]
    if not all(_ring(r, ends) for r in rims):
        return
    rails = {e for e in incidence if len(layers[e]) == 2}
    if not rails:
        return
    for e in rails:
        a, b = ends[e]
        if not math.isclose(lengths[e], high-low, rel_tol=1e-6, abs_tol=1e-6):
            return
        if any(abs(positions[a][k]-positions[b][k]) > 1e-6 for k in range(3) if k != axis):
            return
    periodic = len(sides) == 1 and len(rails) == 1
    if any(n != (1 if periodic and e in rails else 2) for e, n in incidence.items()):
        return
    pairs = []
    for f in sides:
        chains = [r & edges[f] for r in rims]
        side_rails = edges[f] & rails
        if not all(chains) or edges[f] != side_rails.union(*chains):
            return
        if periodic:
            seam = next(iter(rails))
            if any(len(ends[seam] & set().union(*(ends[e] for e in r))) != 1 for r in rims):
                return
            # Native card lengths are tessellated. This is only a screening
            # tolerance for flagging a possible seam, never a pairing proof.
            if not math.isclose(*(sum(lengths[e] for e in r) for r in rims), rel_tol=.01):
                return
        else:
            if len(side_rails) != 2 or not all(_connected(chain, ends) for chain in chains):
                return
            for chain in chains:
                tips = {v for v, n in Counter(v for e in chain for v in ends[e]).items() if n == 1}
                if any(len(ends[e] & tips) != 1 for e in side_rails):
                    return
            x, y = [_chain(chain, ends, positions, axis, lengths) for chain in chains]
            if not x or not y or not any(
                all(math.dist(a, b) <= 1e-6 for a, b in zip(x[0], order)) for order in (y[0], y[0][::-1])
            ):
                return
            if not math.isclose(x[1], y[1], rel_tol=1e-5, abs_tol=1e-6):
                return
        totals = [sum(segments[e] for e in chain) if all(segments[e] for e in chain) else None
                  for chain in chains]
        pairs.append({"side_face_id": f, "cap_chains": [sorted(c) for c in chains],
                      "segment_totals": totals, "matched": None not in totals and totals[0] == totals[1]})
    counts = {segments[e] for e in rails}
    result = {"axis": "XYZ"[axis], "distance": high-low, "cap_face_groups": caps,
              "rail_cons_ids": sorted(rails), "layers": next(iter(counts)) if len(counts) == 1 else None,
              "side_chains": pairs, "requires_layout_transfer": any(len(c) > 1 for c in caps)}
    totals = [sum(segments[e] for e in r) if all(segments[e] for e in r) else None for r in rims]
    result["cap_segment_totals"] = totals
    result["even_boundary"] = [n % 2 == 0 if n is not None else None for n in totals]
    result["chain_conflict_faces"] = [p["side_face_id"] for p in pairs if not p["matched"]]
    if periodic:
        result["possible_seam_cons_id"] = next(iter(rails))
        result["single_vertex_rim_cons_ids"] = sorted(e for r in rims for e in r if len(ends[e]) == 1)
        result["requires_periodic_review"] = True
        known = next((n for n in totals if n), None)
        result["rim_total_to_review"] = known if known and known % 2 == 0 else None
    return result


def _layout_review(hint, locked):
    """Assess a common perimeter without assuming each cap maps as one quad."""
    pairs = hint["side_chains"]
    if hint.get("requires_periodic_review"):
        return {"strategy": "verify_periodic_seam", "usable_for_mutation": False}
    if len(pairs) == 3:
        return {"strategy": "partition_into_three_quad_patches", "usable_for_mutation": False,
                "checks": ["even_boundary", "paired_edge_splits", "junction_inside_each_patch",
                           "consistent_signed_quad_corners", "shared_grid_ids"]}
    # Preserve the composite chain. The single edge on the other cap may need
    # to break its original four-edge mapping constraint, requiring a new layout.
    if not hint["requires_layout_transfer"]:
        return None
    totals = []
    for pair in pairs:
        a, b = pair["cap_chains"]
        n, m = pair["segment_totals"]
        if not n or not m:
            return None
        if n != m:
            if (len(a) == 1) == (len(b) == 1):
                return None
            single = a if len(a) == 1 else b
            if single[0] in locked:
                return None
            n = m if single == a else n
        totals.append(n)
    if sum(totals) % 2:
        adjustable = [i for i, pair in enumerate(pairs)
                      if all(len(c) == 1 and c[0] not in locked for c in pair["cap_chains"])
                      and totals[i] < 10000]
        if not adjustable:
            return None
        totals[max(adjustable, key=totals.__getitem__)] += 1
    return {"strategy": "transfer_cap_partitions", "usable_for_mutation": False,
            "side_totals_to_review": [{"face_id": pair["side_face_id"], "segments": n}
                                      for pair, n in zip(pairs, totals)],
            "requires_new_cap_layout": any(pair["segment_totals"] != [n,n] for pair, n in zip(pairs, totals))}


def candidates(faces, edges, ends, positions, lengths, segments, locked=()):
    if not positions or any(not ends[e] or len(ends[e]) > 2 for f in faces for e in edges[f]):
        return []
    result = []
    for axis in range(3):
        hint = _candidate(axis, faces, edges, ends, positions, lengths, segments)
        if hint:
            hint["layout_review"] = _layout_review(hint, locked)
            result.append(hint)
    return result
