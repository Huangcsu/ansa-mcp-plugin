"""Group identical native boundary references. Do not infer coincident CAD from area."""

from collections import defaultdict

from . import geometry_features as features, inspection, meshing


def groups(rows):
    by_edges = defaultdict(list)
    for row in rows:
        key = tuple(sorted(row["cons_ids"]))
        if not key or len(set(key)) != len(key):
            raise ValueError("Incomplete or duplicate CONS on interface FACE")
        by_edges[key].append(row["face_id"])
    return [{"face_ids": sorted(faces), "cons_ids": list(key)}
            for key, faces in sorted(by_edges.items()) if len(faces) > 1]


def guard(base, mesh, deck, selected, rows):
    selected = set(selected)
    for group in groups(rows):
        ids = set(group["face_ids"])
        requested = ids & selected
        if len(requested) > 1:
            raise ValueError(f"FACEs {sorted(requested)} share one CONS boundary. Mesh only one owner")
        if requested:
            for peer in sorted(ids - requested):
                _, row, shells = meshing._face_snapshot(base, mesh, deck, peer)
                if shells or row["macro_face_ids"] != [peer]:
                    raise ValueError(f"Interface peer FACE {peer} is meshed or has ambiguous Macro ownership")


def inspect(state, base, mesh, deck, params):
    inspection._params(params, ("deck", "face_ids"), ("face_blocks", "target_length"))
    if ("face_blocks" in params) != ("target_length" in params):
        raise ValueError("face_blocks and target_length must be provided together")
    witness, _ = features._witness(state, base, deck,
        {"face_ids": params["face_ids"], "curve_ids": []}, {"scoped_export_calls": 0},
        face_limit=100, all_active_decks=True)
    found = groups(witness["face_boundaries"])
    for group in found:
        owners = []
        for face_id in group["face_ids"]:
            _, row, shells = meshing._face_snapshot(base, mesh, deck, face_id)
            owners.append({"face_id": face_id, "macro_face_ids": row["macro_face_ids"],
                           "macro_shell_count": len(shells)})
        group["members"] = owners
    selected = set(params["face_ids"])
    outside = sorted({i for edge in witness["boundaries"] for i in edge["face_ids"]} - selected)
    extra = {}
    if "face_blocks" in params:
        from . import block_coordination
        extra["coordination"] = block_coordination.coordinate(
            base, mesh, deck, witness, found, params["face_blocks"], params["target_length"])
    return {**extra, "ok": True, "same_boundary_groups": found, "adjacent_outside_face_ids": outside,
            "face_count": len(selected), "source_snapshot_sha256": witness["source_snapshot_sha256"],
            "usable_for_mutation": False, "shared_mesh_verified": False,
            "limitations": "Selected FACE IDs only. Equal CONS sets do not prove identical surfaces or shared nodes."}
