"""Guard native topology operations with the same model, scope and verified backup."""

import math

from . import geometry_features, inspection, structured_evidence, structured_native, volume_meshing


_FIELDS = {
    "geometry_remove_double": ("face_pairs", "tolerance", "similarity", "keep"),
    "mesh_circular": ("face_id", "edges_per_cons", "radius_tol"),
    "mesh_regions": ("face_blocks",),
}


def _implementation(kind):
    if kind == "geometry_remove_double":
        from . import native_duplicates
        return native_duplicates
    if kind == "mesh_circular":
        from . import native_circular
        return native_circular
    if kind == "mesh_regions":
        from . import native_regions
        return native_regions
    raise ValueError("Unknown topology operation")


def _validate(kind, args):
    for key in ("tolerance", "similarity", "radius_tol"):
        if key in args:
            x = args[key]
            if type(x) not in (float, int) or not math.isfinite(x) or x <= 0 or (key != "tolerance" and x > 100):
                raise ValueError(f"Invalid {key}")
    if kind == "mesh_circular":
        inspection._id_list([args["face_id"]], "face_id")
        count = args["edges_per_cons"]
        if type(count) is not int or not 2 <= count <= 100:
            raise ValueError("Invalid edges_per_cons")
        return [args["face_id"]]
    pairs = kind == "geometry_remove_double"
    groups = args["face_pairs" if pairs else "face_blocks"]
    if type(groups) is not list or not 1 <= len(groups) <= (60 if pairs else 20):
        raise ValueError("Invalid FACE group count")
    ids = set()
    for group in groups:
        inspection._id_list(group, "FACE group", 100)
        if pairs and (len(group) != 2 or ids.intersection(group) or args["keep"] not in ("positive", "negative")):
            raise ValueError("Expected disjoint FACE pairs and an explicit native keep side")
        ids.update(group)
    if len(ids) > 120:
        raise ValueError("At most 120 distinct faces per review")
    return sorted(ids)


def _bounded(state, deck, kind, result):
    result = structured_evidence._json_result(result)
    if len(structured_evidence._encoded(result)) <= 192 * 1024:
        return result
    report = structured_evidence.store_report(state, deck, kind, result)
    for key in ("ok", "ready", "apply_available", "review_face_ids", "plan_sha256", "backup", "api_called",
                "possible_effects", "recovery_required"):
        if key in result:
            report[key] = result[key]
    return report


def execute(state, tool, params):
    state.assert_main()
    from ansa import base, constants, mesh

    kind, action = tool.rsplit("_", 1)
    impl = _implementation(kind)
    fields = _FIELDS[kind]
    applying = action == "apply"
    inspection._params(params, ("deck",) + fields + (("expected_plan_sha256", "backup_path") if applying else ()))
    deck = inspection._deck(base, params)
    structured_native._check_structured_deck(constants, deck)
    args = {key: params[key] for key in fields}
    scope = _validate(kind, args)
    context = volume_meshing._execution_context(state, deck)

    def prepare():
        evidence = impl.plan(base, mesh, deck, args)
        volume_meshing._same_context(state, deck, context)
        digest = geometry_features._hash([kind, context, args, structured_evidence._json_result(evidence)])
        return evidence, digest

    evidence, digest = prepare()
    if kind == "mesh_circular":
        # NumberPerimeters also affects every adjacent Macro sharing those CONS.
        scope = sorted(set(scope).union(row["face_id"] for row in evidence["neighbors"]))
        if len(scope) > 120:
            raise ValueError("Circular operation exceeds the FACE review budget")
    meta = dict(plan_sha256=digest, review_face_ids=scope, deck=deck)
    available = evidence.get("ready", True) and evidence.get("volumes", {}).get("status") != "matched"
    if not applying:
        return _bounded(state, deck, tool, {**evidence, **meta, "apply_available": available, "ok": True})
    if params["expected_plan_sha256"] != digest:
        raise ValueError("Stale topology plan; inspect the current model and plan again")
    if not available:
        raise ValueError("Review surface errors or existing volumes before detection")
    backup = structured_native._backup_preflight(base, params)
    result = dict(**meta, ok=False, api_called=False, possible_effects=True, recovery_required=True)
    try:
        result["backup"] = structured_native._verify_backup(base, constants, *backup)
        if prepare()[1] != digest:
            raise RuntimeError("Topology plan changed during backup")
        result["api_called"] = True
        observed = impl.apply(base, mesh, deck, args, evidence)
        volume_meshing._same_context(state, deck, context)
        if not isinstance(observed, dict) or observed.get("ok", True) is not True:
            raise RuntimeError("Native topology verification failed")
        return _bounded(state, deck, tool, {**observed, **result, "ok": True,
                                            "possible_effects": False, "recovery_required": False})
    except Exception as exc:
        result.setdefault("backup", structured_native._unconfirmed_backup(backup[0]))
        result["error"] = f"{type(exc).__name__}: {exc}"[:2048]
        return result
