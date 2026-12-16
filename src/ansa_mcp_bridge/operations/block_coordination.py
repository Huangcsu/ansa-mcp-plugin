"""Read-only constraints on explicitly grouped native FACE and CONS identities."""

import math
from collections import Counter, defaultdict
from itertools import combinations

from . import cons_seed, geometry_features as features, meshing, sweep_hints


def _opposites(edges, ends):
    if len(edges) != 4 or any(len(ends[e]) != 2 for e in edges):
        return []
    degrees = Counter(v for e in edges for v in ends[e])
    if len(degrees) != 4 or set(degrees.values()) != {2} or len({ends[e] for e in edges}) != 4:
        return []
    return [(a, b) for a, b in combinations(sorted(edges), 2) if ends[a].isdisjoint(ends[b])]


def _directions(faces, edges, opposite):
    # A side must join exactly one edge of each cap, and these must be opposite.
    for a, b in combinations(faces, 2):
        sides = set(faces) - {a, b}
        if edges[a] & edges[b] or len(edges[a]) != len(sides) or len(edges[b]) != len(sides):
            continue
        rails = set()
        for f in sides:
            left, right = edges[f] & edges[a], edges[f] & edges[b]
            if len(left) != 1 or len(right) != 1 or tuple(sorted(left | right)) not in opposite[f]:
                break
            rails.update(edges[f] - left - right)
        else:
            if len(rails) == len(sides) and len(rails) >= 3:
                yield {"cap_face_ids": [a, b], "sweep_cons_ids": sorted(rails)}


def coordinate(base, mesh, deck, witness, groups, blocks, target):
    if type(blocks) is not list or not 2 <= len(blocks) <= 20:
        raise ValueError("Provide 2–20 explicit FACE blocks")
    target = features._number(target, "target_length", True)
    blocks = [features._ids(ids, 100, "face_blocks") for ids in blocks]
    edges = {r["face_id"]: set(r["cons_ids"]) for r in witness["face_boundaries"]}
    if any(len(b) < 3 for b in blocks) or Counter(f for b in blocks for f in b) != Counter(edges.keys()):
        raise ValueError("face_blocks must partition face_ids exactly once with at least three FACEs per block")
    owners = {f: i for i, block in enumerate(blocks, 1) for f in block}
    boundaries = {r["id"]: r for r in witness["boundaries"]}
    if len(boundaries) > 500:
        raise ValueError("Coordination exceeds 500 CONS")
    ends = {e: frozenset(r["endpoint_topology"]["hot_point_ids"]) for e, r in boundaries.items()}
    opposite = {f: _opposites(ids, ends) for f, ids in edges.items()}
    by_face = {f: meshing._face_snapshot(base, mesh, deck, f)[1] for f in edges}
    interfaces = []
    for group in groups:
        ids = group["face_ids"]
        pair = [owners[f] for f in ids]
        meshed = [f for f in ids if by_face[f]["shell_count"]]
        if len(ids) != 2 or len(set(pair)) != 2 or any(by_face[f]["macro_face_ids"] != [f] for f in ids):
            action = "review_ownership"
        elif len(meshed) == 2:
            action = "inspect_double_mesh"
        elif meshed:
            action = "preserve_existing"
        else:
            action = "select_one_owner"
        interfaces.append({"face_ids": ids, "block_numbers": pair, "action": action,
                           "preserve_face_ids": meshed, "cons_ids": group["cons_ids"]})

    # Transitive constraints include the same CONS used at three-way junctions.
    links = defaultdict(set)
    for pairs in opposite.values():
        for a, b in pairs:
            links[a].add(b)
            links[b].add(a)
    remaining = set(boundaries)
    classes, segments = [], {}
    while remaining:
        todo, component = [min(remaining)], set()
        while todo:
            e = todo.pop()
            if e in remaining:
                remaining.remove(e)
                component.add(e)
                todo.extend(links[e])
        fixed, unknown, current = [], [], {}
        for e in sorted(component):
            row = cons_seed._boundary(base, deck, features._entity(base, deck, "CONS", e))
            settings = row["native_fields"]
            current[e] = row["segments"]
            if row["segments"] is None or settings["Collapsed"] != "NO" or settings["Biasing"] != "LINEAR":
                unknown.append(e)
            if settings["Frozen"] != "NO" or any(
                f not in by_face or by_face[f]["shell_count"] or by_face[f]["macro_face_ids"] != [f]
                or by_face[f]["fields"]["Frozen"] != "NO"
                for f in row["face_ids"]
            ):
                fixed.append(e)
        inherited = {current[e] for e in fixed}
        longest = max(boundaries[e]["native_card_length"] for e in component)
        count = None
        if unknown:
            status = "unsupported"
        elif len(inherited) > 1:
            status = "fixed_conflict"
        else:
            status = "inherited" if fixed else "proposed"
            ratio = longest / target
            count = next(iter(inherited)) if fixed else max(1, round(ratio)) if math.isfinite(ratio) else 10001
            if count > 10000:
                status, count = "over_budget", None
        changed = sorted(e for e in component if count and current[e] != count)
        scope = sorted({f for e in changed for f in boundaries[e]["face_ids"]})
        proposal = None
        if changed and len(scope) <= 20 and len(changed) <= 32 and (count + 1) * len(changed) <= 10000:
            proposal = {"face_ids": scope, "assignments": [{"cons_id": e, "segments": count} for e in changed]}
        classes.append({"cons_ids": sorted(component), "fixed_cons_ids": fixed, "unresolved_cons_ids": unknown,
                        "status": status, "segments": count, "current_segments": [current[e] for e in sorted(component)],
                        "changed_cons_ids": changed, "seed_read_proposal": proposal})
        segments.update(dict.fromkeys(component, count))

    positions = {v["id"]: v["position"] for v in witness.get("vertices", [])}
    lengths = {e: r["native_card_length"] for e, r in boundaries.items()}
    locked = {e for group in classes if group["fixed_cons_ids"] or not group["segments"]
              for e in group["cons_ids"]}
    results = []
    for i, faces in enumerate(blocks, 1):
        incidence = Counter(e for f in faces for e in edges[f])
        unmatched = sorted(e for e, n in incidence.items() if n != 2)
        candidates = [] if unmatched else list(_directions(faces, edges, opposite))
        for item in candidates:
            counts = {segments[e] for e in item["sweep_cons_ids"]}
            item["layers"] = next(iter(counts)) if len(counts) == 1 else None
            item["requires_cap_quad_layout"] = any(not opposite[f] for f in item["cap_face_ids"])
        hints = sweep_hints.candidates(faces, edges, ends, positions, lengths, segments, locked)
        results.append({"block_number": i, "unpaired_cons_ids": unmatched,
                        "axis_sweep_candidates": hints,
                        "unmapped_face_ids": [f for f in faces if not opposite[f]],
                        "topological_cap_candidates": candidates})
    return {"blocks": results, "interfaces": interfaces, "division_groups": classes,
            "target_length": target, "geometry_verified": False, "usable_for_mutation": False}


def expected_skin(report):
    """Use the native FACE skin independently of solid connectivity."""
    owners = defaultdict(list)
    for volume in report["volumes"]:
        if not volume["caps_match_complete_boundary"] or not volume["face_mesh_membership_complete"]:
            raise ValueError("Complete caps and unique meshed Macro membership required on every block")
        for f in volume["face_ids"]:
            owners[f].append(volume["volume_id"])
    by_face = {row["face_id"]: row for row in report["face_membership"]}
    pairs = defaultdict(list)
    exterior = []
    for f, ids in sorted(owners.items()):
        if len(ids) > 2:
            raise ValueError(f"Non-manifold FACE {f}")
        facets = [row["nodes"] for row in by_face[f]["shells"]]
        if not facets:
            raise ValueError(f"No independent boundary mesh on FACE {f}")
        if len(ids) == 1:
            exterior.extend(facets)
        else:
            pairs[tuple(sorted(ids))].extend(facets)
    if not pairs:
        raise ValueError("No shared native FACE. Equal CONS or coincident coordinates cannot replace shared FACE ownership")
    interfaces = [{"id": f"{a}-{b}", "blocks": [f"VOLUME:{a}", f"VOLUME:{b}"], "facets": facets}
                  for (a, b), facets in sorted(pairs.items())]
    return exterior, interfaces


def audit_volumes(state, base, mesh, constants, deck, ids, components):
    from . import map_block_inspection, mesh_audit, structured_native as native
    if type(ids) is not list or not 2 <= len(ids) <= 20:
        raise ValueError("Choose 2–20 filled Map Blocks")
    report = map_block_inspection.capture(state, base, mesh, constants, deck, ids)
    exterior, interfaces = expected_skin(report)
    solids = []
    for ident in report["volume_ids"]:
        volume = features._entity(base, deck, "VOLUME", ident)
        members = base.CollectEntities(deck, volume, native._solid_kind(deck))
        if not members:
            raise ValueError(f"VOLUME {ident} has no confirmed solids")
        solids.extend(e._id for e in members)
    snapshot = native.capture_mesh(base, constants, deck, solids, allow_structured_decks=True)
    if {e["block_id"] for e in snapshot["elements"]} != {f"VOLUME:{i}" for i in ids}:
        raise ValueError("Every SOLID must have exactly one confirmed VOLUME owner")
    result = mesh_audit.audit_snapshot(snapshot, interfaces=interfaces, expected_boundary=exterior,
                                       expected_components=components, protected_cylinders=None)
    result.update(snapshot_sha256=snapshot["snapshot_sha256"], source_snapshot_sha256=report["source_snapshot_sha256"],
                  input_origin="ANSA_main_thread", regeneration_status="incomplete",
                  geometry_membership_origin="native_MapBlock_FACE_SHELL")
    _summarize(result, interfaces)
    return result


def _summarize(result, interfaces):
    section = result["sections"]["interfaces"]
    affected = {b for group in section["groups"] if group["status"] != "pass" for b in group["blocks"]}
    affected.update(b for item in section["unlisted_actual_facets"] for b in item["blocks"])
    result["summary"].update(interface_status=section["status"],
        interface_facet_count=sum(len(g["facets"]) for g in interfaces),
        inspect_volume_ids=sorted(int(b.split(":")[1]) for b in affected),
        boundary_origin="native_MapBlock_FACE_SHELL", usable_for_mutation=False)
