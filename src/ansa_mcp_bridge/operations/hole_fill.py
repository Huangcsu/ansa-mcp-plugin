"""Fill strictly selected internal round CAD holes with ANSA's native operation."""

from collections import Counter
from hashlib import sha256

from . import batchmesh_run, entity_catalog as catalog, inspection
from . import structured_native as native, volume_meshing as volume


_MAX_ITEMS = 100
_HOLE_FLAGS = ("Connection", "Proximity", "Washer", "Fill", "Patch")
_PART_DISPLAY_FIELDS = {"Mass", "Area", "COG x", "COG y", "COG z", "Last Edit", "Features Status"}


def _normalise(params, applying):
    required = ("deck", "part_ids", "max_diameter")
    if applying:
        required += ("expected_plan_sha256", "backup_path")
    clean = dict(inspection._params(params, required, ("exclude_feature_ids",)))
    clean["part_ids"] = sorted(inspection._id_list(clean["part_ids"], "part_ids", _MAX_ITEMS))
    clean["exclude_feature_ids"] = sorted(inspection._id_list(
        clean.get("exclude_feature_ids", []), "exclude_feature_ids", _MAX_ITEMS, allow_empty=True,
    ))
    diameter = native._finite(clean["max_diameter"], "max_diameter")
    if diameter <= 0:
        raise ValueError("max_diameter must be greater than zero")
    clean["max_diameter"] = diameter
    if applying and (type(clean["expected_plan_sha256"]) is not str
                     or not native._SHA256_RE.fullmatch(clean["expected_plan_sha256"])):
        raise ValueError("expected_plan_sha256 must contain 64 lowercase hexadecimal characters")
    return clean


def _keys(base, deck, entities, kind):
    refs = batchmesh_run._references(base, deck, entities, f"native {kind} readback")
    if any(ref["type"] != kind for ref in refs):
        raise RuntimeError(f"native {kind} readback returned another entity type")
    return {batchmesh_run._key(ref) for ref in refs}


def _hole_boundary(base, deck, model, part_id, feature):
    refs = feature["contents"]
    cons = sorted(batchmesh_run._key(ref) for ref in refs if ref["type"] == "CONS")
    parts = model["parts"]
    owned = parts["members_by_part"][("ANSAPART", part_id)]
    shared = set(model["shared_members"])
    if not cons or set(cons) - (owned - shared):
        raise ValueError("hole has no complete owned CONS boundary")
    face_keys, hot_points = set(), set()
    for _, cid in cons:
        fields = model["rows"]["CONS", cid]["fields"]
        if fields.get("Frozen") != "NO" or fields.get("Collapsed") != "NO":
            raise ValueError("hole boundary must be unfrozen and non-collapsed")
        edge, _ = catalog._get_entity(base, deck, "CONS", cid)
        adjacent = _keys(base, deck, base.GetFacesOfCons(edge), "FACE")
        if len(adjacent) != 1:
            raise ValueError("each hole CONS must bound exactly one CAD face")
        face_keys.update(adjacent)
        hot_points.update(
            batchmesh_run._key(ref) for _, ref in volume._collect(base, deck, "HOT POINT", container=edge)
        )
    if len(face_keys) != 1 or (face_keys | hot_points) - (owned - shared):
        raise ValueError("hole must be internal to one owned CAD face with unshared boundary points")
    face_key = next(iter(face_keys))
    face_row = model["rows"][face_key]
    fields = face_row["fields"]
    if (
        fields.get("Frozen") != "NO" or fields.get("Link Type") != "NO LINK"
        or str(fields.get("Num. Volumes")).strip() != "0"
        or type(fields.get("Num. Perims")) is not int or fields["Num. Perims"] < 2
    ):
        raise ValueError("host face must be unfrozen, unlinked, outside a VOLUME and have an internal perimeter")
    for _, hid in hot_points:
        point, _ = catalog._get_entity(base, deck, "HOT POINT", hid)
        if _keys(base, deck, base.GetConsOfHotPoints(point), "CONS") - set(cons):
            raise ValueError("hole boundary point is attached to a different CONS")
    return {
        "face_id": face_key[1],
        "cons_ids": [cid for _, cid in cons],
        "hot_point_ids": sorted(hid for _, hid in hot_points),
    }


def _capture_model(base, mesh, deck, part_ids):
    for part_id in part_ids:
        catalog._get_entity(base, deck, "ANSAPART", part_id)
    return batchmesh_run._model_snapshot(base, mesh, deck, part_ids)


def _prepare(state, base, mesh, deck, clean):
    context = volume._execution_context(state, deck)
    model = _capture_model(base, mesh, deck, clean["part_ids"])
    if model["element_keys"] & model["target_keys"] or model["face_shells"]:
        raise ValueError("hole fill requires unmeshed selected CAD Parts")
    selected, skipped = [], []
    found = set()
    excluded = set(clean["exclude_feature_ids"])
    for part_id in clean["part_ids"]:
        key = ("ANSAPART", part_id)
        if model["rows"][key]["fields"].get("Features Status") != "Recognized":
            raise ValueError(f"ANSAPART {part_id} requires Recognized Features Status")
        for feature in model["parts"]["features_by_part"][key]:
            kind, fid = batchmesh_run._key(feature["entity"])
            if kind != "HOLE 2D":
                continue
            if fid in found or (kind, fid) in model["parts"]["shared_features"]:
                raise ValueError(f"HOLE 2D {fid} has ambiguous Part ownership")
            found.add(fid)
            fields = model["rows"][kind, fid]["fields"]
            row = {"part_id": part_id, "feature_id": fid, "shape": fields.get("Shape")}
            if row["shape"] != "Round":
                skipped.append({**row, "reason": "not_round"})
                continue
            diameter = native._finite(fields.get("Diam./Size"), f"HOLE 2D {fid} Diam./Size")
            if diameter <= 0:
                raise RuntimeError(f"HOLE 2D {fid} has an invalid native diameter")
            row["diameter"] = diameter
            if fid in excluded:
                skipped.append({**row, "reason": "excluded"})
            elif diameter >= clean["max_diameter"]:
                skipped.append({**row, "reason": "at_or_above_threshold"})
            elif any(fields.get(flag) != "NO" for flag in _HOLE_FLAGS):
                skipped.append({**row, "reason": "protected_or_unreadable_hole_flags"})
            else:
                try:
                    selected.append({**row, **_hole_boundary(base, deck, model, part_id, feature)})
                except ValueError as exc:
                    skipped.append({**row, "reason": str(exc)})
    if excluded - found:
        raise ValueError(f"excluded hole IDs are absent in the selected Parts: {sorted(excluded - found)}")
    if len(selected) > _MAX_ITEMS:
        raise ValueError(f"hole fill is limited to {_MAX_ITEMS} candidates per plan")
    cons_ids = [cid for row in selected for cid in row["cons_ids"]]
    if len(set(cons_ids)) != len(cons_ids):
        raise ValueError("fill candidates share a native CONS")
    selected.sort(key=lambda row: (row["part_id"], row["feature_id"]))
    skipped.sort(key=lambda row: (row["part_id"], row["feature_id"]))
    model["host_boundaries"] = {}
    for face_id in sorted({row["face_id"] for row in selected}):
        face, _ = catalog._get_entity(base, deck, "FACE", face_id)
        model["host_boundaries"]["FACE", face_id] = _keys(
            base, deck, base.CollectEntities(deck, face, "CONS"), "CONS",
        )
    binding = {
        "context": context,
        "request": {key: clean[key] for key in ("part_ids", "max_diameter", "exclude_feature_ids")},
        "candidates": selected,
        "scope": sha256(volume._encoded(model["scope"])).hexdigest(),
        "host_boundaries": [(key, sorted(members)) for key, members in model["host_boundaries"].items()],
        "part_members": [
            (key, sorted(values), model["parts"]["signatures"][key])
            for key, values in sorted(model["parts"]["members_by_part"].items())
        ],
    }
    volume._same_context(state, deck, context)
    return model, context, {
        **binding["request"], "deck": deck,
        "plan_sha256": sha256(volume._encoded(binding)).hexdigest(),
        "candidate_count": len(selected), "candidates": selected,
        "skipped_count": len(skipped), "skipped": skipped[:_MAX_ITEMS],
        "skipped_truncated": len(skipped) > _MAX_ITEMS,
        "apply_available": bool(selected),
    }


def _without_fields(row, ignore, *, derived_geometry=False):
    kept = {**row, "fields": {name: value for name, value in row["fields"].items() if name not in ignore}}
    if derived_geometry:
        kept["geometry"] = {"bounds": row["geometry"]["bounds"], "normal": row["geometry"]["normal"]}
    return kept


def _verify(base, deck, before, after, candidates):
    holes = {("HOLE 2D", row["feature_id"]) for row in candidates}
    cons = {("CONS", cid) for row in candidates for cid in row["cons_ids"]}
    points = {("HOT POINT", hid) for row in candidates for hid in row["hot_point_ids"]}
    touched_parts = {("ANSAPART", row["part_id"]) for row in candidates}
    face_counts = Counter(("FACE", row["face_id"]) for row in candidates)
    old, new = before["rows"], after["rows"]
    deleted = set(old) - set(new)
    if (holes | cons) - deleted or deleted - (holes | cons | points) or set(new) - set(old):
        raise RuntimeError("native fill did not remove exactly the planned hole boundaries or created new entities")
    for key in set(old) & set(new):
        left, right = old[key], new[key]
        if key in touched_parts:
            left = _without_fields(left, _PART_DISPLAY_FIELDS)
            right = _without_fields(right, _PART_DISPLAY_FIELDS)
        elif key in face_counts:
            if (
                right["fields"].get("Num. Perims") != left["fields"]["Num. Perims"] - face_counts[key]
                or right["geometry"]["area"] <= left["geometry"]["area"]
            ):
                raise RuntimeError(f"FACE {key[1]} did not close the planned internal perimeters")
            left = _without_fields(left, {"Num. Perims"}, derived_geometry=True)
            right = _without_fields(right, {"Num. Perims"}, derived_geometry=True)
        if left != right:
            raise RuntimeError(f"unexpected change to protected {key[0]} {key[1]}")
    for key, members in before["parts"]["members_by_part"].items():
        if after["parts"]["members_by_part"][key] != members - deleted:
            raise RuntimeError(f"unexpected Part {key[1]} native membership change")
        original = before["parts"]["features_by_part"][key]
        current = after["parts"]["features_by_part"][key]
        expected = {
            batchmesh_run._key(row["entity"]): row for row in original
            if batchmesh_run._key(row["entity"]) not in holes
        }
        if {batchmesh_run._key(row["entity"]): row for row in current} != expected:
            raise RuntimeError(f"unexpected Part {key[1]} Feature membership change")
    for key in face_counts:
        face, _ = catalog._get_entity(base, deck, *key)
        surviving = _keys(base, deck, base.CollectEntities(deck, face, "CONS"), "CONS")
        expected = before["host_boundaries"][key] - cons
        if surviving != expected:
            raise RuntimeError(f"FACE {key[1]} has unexpected surviving perimeter membership")


def execute(state, tool, params):
    state.assert_main()
    from ansa import base, constants, mesh

    if tool not in {"hole_fill_plan", "hole_fill_apply"}:
        raise ValueError(f"unsupported hole fill operation: {tool!r}")
    applying = tool == "hole_fill_apply"
    clean = _normalise(params, applying)
    deck = catalog._deck(base, clean)
    cards = native.mesh_cards(deck, constants)
    if applying and not cards.model_write_validated:
        raise NotImplementedError("no validated mesh write layout for this deck")
    fill = inspection._require_api(base, "FillHoleGeom", "ansa.base.FillHoleGeom")
    before, context, plan = _prepare(state, base, mesh, deck, clean)
    if not applying:
        return {"ok": True, "status": "planned", "mode": "plan", "read_only": True,
                "usable_for_mutation": False, **plan}
    if not plan["apply_available"]:
        raise ValueError("hole fill plan has no eligible candidates")
    if plan["plan_sha256"] != clean["expected_plan_sha256"]:
        raise ValueError("hole fill plan is stale: request, native candidates, scope or context changed")

    backup_path, current_path, fingerprint = native._backup_preflight(base, clean)
    result = {**plan, "ok": False, "status": "failed", "mode": "apply", "api_called": False,
              "scope_verified": False, "mesh_generated": False, "possible_effects": False,
              "recovery_required": False}
    try:
        result["backup"] = native._verify_backup(base, constants, backup_path, current_path, fingerprint)
        before, _, refreshed = _prepare(state, base, mesh, deck, clean)
        if refreshed["plan_sha256"] != plan["plan_sha256"]:
            raise ValueError("hole fill plan changed after backup")
        cons = [catalog._get_entity(base, deck, "CONS", cid)[0]
                for row in plan["candidates"] for cid in row["cons_ids"]]
        volume._same_context(state, deck, context)
    except Exception as exc:
        result.setdefault("backup", native._unconfirmed_backup(backup_path))
        return {**result, "error": native._error_text(exc),
                "possible_effects": True, "recovery_required": True}

    result["api_called"] = True
    errors = []
    try:
        status = fill(cons, False, False, False, only_internal_perimeters=True)
        if type(status) is not int or status != 0:
            raise RuntimeError("FillHoleGeom returned an unexpected value")
        result["native_return"] = status
    except Exception as exc:
        errors.append(native._error_text(exc))
    try:
        volume._same_context(state, deck, context)
        after = _capture_model(base, mesh, deck, clean["part_ids"])
        _verify(base, deck, before, after, plan["candidates"])
    except Exception as exc:
        errors.append(native._error_text(exc))
    else:
        result.update(scope_verified=True, filled=plan["candidates"], filled_count=plan["candidate_count"])
    if errors:
        return {**result, "status": "partial", "error": " | ".join(errors)[:4096],
                "recovery_required": True, "possible_effects": True}
    return {**result, "ok": True, "status": "applied"}
