"""Prove an extrusion of connected rectangular cap patches, before native MapBlock."""

import math
from collections import defaultdict

from . import cad_sweep_topology as topo


def plan(witness, clean, tolerance):
    points = {row["id"]: row["position"] for row in witness["vertices"]}
    edges = {row["id"]: {"endpoints": row["endpoint_topology"]["hot_point_ids"]}
             for row in witness["boundaries"]}
    owners = defaultdict(set)
    loops = {}
    for row in witness["face_boundaries"]:
        face, cons = row["face_id"], row["cons_ids"]
        if len(cons) != 4 or len(set(cons)) != 4:
            raise ValueError(f"FACE {face} needs four complete CONS")
        for edge in cons:
            owners[edge].add(face)
        loop, _ = topo._trace_face_loop(face, cons, edges)
        topo._analyze_face(face, loop, points, tolerance)
        loops[face] = frozenset(loop)
    if set(loops) != set(clean["face_ids"]) or len(set(loops.values())) != len(loops):
        raise ValueError("Incomplete or duplicate FACE domains")
    if any(len(owners[e["id"]]) != 2 or owners[e["id"]] != set(e["face_ids"])
           for e in witness["boundaries"]):
        raise ValueError("Each CONS must belong to exactly two selected FACEs")

    master, slave = (set(clean[k]) for k in ("master_face_ids", "slave_face_ids"))
    bottom = set().union(*(loops[i] for i in master))
    top = set().union(*(loops[i] for i in slave))
    if bottom & top or bottom | top != set(points):
        raise ValueError("Cap vertices must be disjoint and cover the extrusion")
    delta = topo._scale(clean["direction"], clean["distance"])
    mapping = {}
    for i in bottom:
        goal = topo._add(points[i], delta)
        matches = [j for j in top if math.dist(points[j], goal) <= tolerance]
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous translated HOT POINT {i}")
        mapping[i] = matches[0]
    if len(set(mapping.values())) != len(bottom) or set(mapping.values()) != top:
        raise ValueError("Cap translation is not bijective")
    targets = {loops[i]: i for i in slave}
    pairs = []
    for i in sorted(master):
        other = targets.get(frozenset(mapping[j] for j in loops[i]))
        if other is None:
            raise ValueError("Cap patch layout differs across the sweep")
        pairs.append([i, other])

    # Local coordinates work for rotated planar domains as well as global axes.
    first = next(row for row in witness["face_boundaries"] if row["face_id"] == min(master))
    a, b = edges[first["cons_ids"][0]]["endpoints"]
    origin = points[a]
    axis = topo._subtract(points[b], origin)
    u = topo._scale(axis, 1 / math.hypot(*axis))
    v = topo._cross(clean["direction"], u)
    xy = {}
    for i in sorted(bottom):
        d = topo._subtract(points[i], origin)
        if abs(topo._dot(d, clean["direction"])) > tolerance:
            raise ValueError("Master patches must be coplanar and normal to the sweep")
        xy[i] = (topo._dot(d, u), topo._dot(d, v))
    boxes = []
    for i in sorted(master):
        x, y = zip(*(xy[k] for k in loops[i]))
        left, right, low, high = min(x), max(x), min(y), max(y)
        if min(right - left, high - low) <= 2 * tolerance or any(
                sum(math.dist(xy[k], (s, t)) <= tolerance for k in loops[i]) != 1
                for s in (left, right) for t in (low, high)):
            raise ValueError("Each cap patch must be a rectangular tile in the same frame")
        if any(min(right, r) - max(left, l) > tolerance and min(high, h) - max(low, lo) > tolerance
               for l, r, lo, h in boxes):
            raise ValueError("Overlapping cap tiles")
        boxes.append((left, right, low, high))

    # Every exterior cap edge must have exactly its own translated side.
    reached = {min(master)}
    sides = set()
    for _ in range(len(master)):
        for edge, faces in owners.items():
            if faces <= master and faces & reached:
                reached.update(faces)
            elif len(faces & master) == 1:
                side = next(iter(faces - master))
                i, j = edges[edge]["endpoints"]
                if side in slave or loops[side] != {i, j, mapping[i], mapping[j]}:
                    raise ValueError("Side FACE does not span the requested extrusion")
                sides.add(side)
    if reached != master or sides != set(loops) - master - slave:
        raise ValueError("Disconnected caps or incomplete side coverage")
    by_vertices = {frozenset(edge["endpoints"]): i for i, edge in edges.items()}
    if len(by_vertices) != len(edges):
        raise ValueError("Duplicate CONS endpoints in straight sweep")
    side_pairs = []
    for edge, faces in sorted(owners.items()):
        if not faces & master:
            continue
        i, j = edges[edge]["endpoints"]
        target = by_vertices.get(frozenset((mapping[i], mapping[j])))
        if target is None or not owners[target] & slave:
            raise ValueError("Missing translated cap edge")
        connectors = []
        if len(faces & master) == 1:
            for k in (i, j):
                connector = by_vertices.get(frozenset((k, mapping[k])))
                if connector is None or not owners[connector] <= sides:
                    raise ValueError("Incomplete longitudinal side chain")
                connectors.append(connector)
        side_pairs.append({"source_cons_id": edge, "target_cons_id": target,
                           "connector_cons_ids": connectors})
    area = math.fsum((r-l)*(h-lo) for l, r, lo, h in boxes)
    return {"direction": clean["direction"], "distance": clean["distance"], "side_pairs": side_pairs,
            "cap_pairs": pairs, "round_face_ids": sorted(sides), "tolerance": tolerance,
            "expected_volume": area * clean["distance"]}
