"""Create only a new NASTRAN PSOLID for an explicit, existing MAT1."""

from . import cad_map, geometry_features as features, inspection, map_block_inspection
from . import structured_native as native, volume_meshing as guards


def _plan(state, base, constants, params):
    deck = inspection._deck(base, params)
    if deck != constants.NASTRAN or base.CurrentDeck() != deck:
        raise ValueError("PSOLID creation requires the active NASTRAN deck")
    context = guards._execution_context(state, deck)
    mid = native._positive_int(params["material_id"], "material_id")
    pid = native._positive_int(params["property_id"], "property_id")
    faces = sorted(native._id_list(params["face_ids"], "face_ids", 100))
    if not callable(getattr(base, "CreateEntity", None)):
        raise NotImplementedError("base.CreateEntity unavailable")
    _, material = native._property_entity(base, deck, "MAT1", mid, ("MID", "RHO"))
    fields = material["fields"]
    if (fields["MID"] != mid or str(fields.get("DEFINED", "YES")).upper() != "YES"
            or features._number(fields["RHO"], "MAT1 RHO") < 0):
        raise ValueError("Choose a defined MAT1 with explicit nonnegative RHO")
    before = cad_map._snapshot(state, base, deck)
    rows = native._scope_map(before)
    if any(("FACE", i) not in rows for i in faces):
        raise ValueError("All intended FACE IDs must exist")
    if len(rows) >= 10000 or any(row["fields"].get("PID") == pid for row in rows.values()):
        raise ValueError("Choose an unused PID and reserve one entity in the model budget")
    guards._same_context(state, deck, context)
    plan = {"deck": deck, "face_ids": faces, "property_id": pid, "material_id": mid,
            "property_type": "PSOLID", "material_type": "MAT1", "density": fields["RHO"],
            "context": context, "scope_sha256": features._hash(before), "assigns_faces": False}
    return {**plan, "plan_sha256": features._hash(plan)}, before


def execute(state, base, constants, params, applying):
    state.assert_main()
    inspection._params(params, ("deck", "face_ids", "property_id", "material_id") +
                       (("expected_plan_sha256", "backup_path") if applying else ()))
    plan, before = _plan(state, base, constants, params)
    if not applying:
        return {"ok": True, **plan}
    if params["expected_plan_sha256"] != plan["plan_sha256"]:
        raise ValueError("PSOLID plan is stale")
    backup = native._backup_preflight(base, params)
    deck, pid, mid = plan["deck"], plan["property_id"], plan["material_id"]
    result = {"ok": False, "plan_sha256": plan["plan_sha256"], "api_called": False,
              "possible_effects": True, "recovery_required": True}
    try:
        result["backup"] = native._verify_backup(base, constants, *backup)
        if _plan(state, base, constants, params)[0] != plan:
            raise RuntimeError("Model changed during backup")
        result["api_called"] = True
        prop = base.CreateEntity(deck, "PSOLID", {"PID": pid, "MID": mid})
        if prop is None or prop._id != pid or prop.ansa_type(deck) != "PSOLID":
            raise RuntimeError("Native PSOLID creation did not return the requested PID")
        _, evidence = map_block_inspection.property_preflight(base, deck, pid)
        if evidence["material_id"] != mid or evidence["density"] != plan["density"]:
            raise RuntimeError("New PSOLID material differs from plan")
        after = cad_map._snapshot(state, base, deck)
        rows = native._scope_map(after)
        if rows.pop(("PSOLID", pid), None) is None or rows != native._scope_map(before):
            raise RuntimeError("Expected only the requested PSOLID to be added")
        if any(before[k] != after[k] for k in ("grids", "perimeters", "cad_sha256")):
            raise RuntimeError("Geometry or mesh changed during property creation")
        guards._same_context(state, deck, plan["context"])
        result.update(ok=True, possible_effects=False, recovery_required=False,
                      property_id=pid, material_id=mid, property_type="PSOLID",
                      density=evidence["density"], assigns_faces=False)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result
