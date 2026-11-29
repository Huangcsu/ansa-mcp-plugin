"""Explicit, single-Feature native Treatment binding with unverified readback."""

from collections import Counter
import hashlib
import re

from . import (
    _params,
    entity_catalog as catalog,
    model_features as reads,
    structured_native as native,
    volume_meshing as volume,
)


_MAX_TREATMENT_BYTES = 16 * 1024
_MAX_MEMBERS = 5000
_MAX_FEATURE_RECORD_BYTES = 256 * 1024
_TOOLS = frozenset({"feature_treatment_plan", "feature_treatment_apply"})
_TREATMENT_FIELDS = {"HOLE 2D": "treatment_hole_2d", "FILLET": "treatment_fillet"}
_FILLET_ROW_SETTINGS = {
    "defeaturing": "false",
    "defeaturing_option": "split",
    "forbid_join_perimeters_created_from_split": "false",
    "join_upper_lower_perimeters_during_split": "true",
    "length": "false",
    "length_value": "none",
    "rows": "true",
    "rows_option": "specific",
    "custom_distortion": "false",
    "distortion_distance": "20%",
    "distortion_angle": "0.",
    "even_rows": "false",
}
_FILLET_FIELDS = frozenset(_FILLET_ROW_SETTINGS) | {"name", "rows_number"}
_TREATMENT_WARNING = (
    "Native custom Treatment was submitted, but binding and parameter readback "
    "are unavailable. Verify the intended mesh effect with a later explicit "
    "Batch operation; this call generated no mesh and does not establish "
    "engineering acceptance."
)


def _hash(value):
    return hashlib.sha256(volume._encoded(value)).hexdigest()


def _error_text(exc):
    return f"{type(exc).__name__}: {exc}"[:2048]


def _native_return(value):
    if value is None or type(value) in (bool, int, float, str):
        return value
    if type(value) in (list, dict):
        try:
            volume._encoded(value)
        except (TypeError, ValueError):
            pass
        else:
            return value
    return f"{type(value).__name__}: {value!r}"[:1024]


def _treatment(value, field):
    if type(value) is not str:
        raise TypeError(f"{field} must be a string")
    if not value or not value.strip():
        raise ValueError(f"{field} must be nonempty")
    if "\n" in value or "\r" in value:
        raise ValueError(f"{field} must not contain newline characters")
    if len(value.encode("utf-8")) > _MAX_TREATMENT_BYTES:
        raise ValueError(f"{field} exceeds the 16 KiB payload bound")
    if field == "treatment_fillet":
        _validate_fillet_rows(value)
    return value


def _validate_fillet_rows(value):
    if not value.isprintable():
        raise ValueError("treatment_fillet must contain printable characters only")
    treatment_id, *entries = value.split("||")
    if not re.fullmatch(r"[0-9]+", treatment_id.strip()):
        raise ValueError("treatment_fillet must start with its native numeric identifier")
    fields = {}
    for entry in entries:
        name, sep, setting = (item.strip() for item in entry.partition("="))
        if not sep or not setting or "=" in setting or "|" in setting or name in fields:
            raise ValueError("treatment_fillet requires unique native name = value fields")
        fields[name] = setting
    if fields.keys() != _FILLET_FIELDS:
        raise ValueError("treatment_fillet requires the complete native FILLET field set")
    for name, expected in _FILLET_ROW_SETTINGS.items():
        if fields[name] != expected:
            raise ValueError(f"treatment_fillet fixed-row mode requires {name} = {expected}")
    if not re.fullmatch(r"[1-9][0-9]*", fields["rows_number"]):
        raise ValueError("treatment_fillet requires a positive integer rows_number")


def _normalize(params, *, applying):
    required = ("deck", "part_id", "feature_type", "feature_id")
    if applying:
        required += ("expected_plan_sha256", "backup_path")
    _params(params, required, (*_TREATMENT_FIELDS.values(), "clear_treatment"))
    deck = native._positive_int(params["deck"], "deck")
    part_id = native._positive_int(params["part_id"], "part_id")
    feature_id = native._positive_int(params["feature_id"], "feature_id")
    feature_type = params["feature_type"]
    if type(feature_type) is not str or feature_type not in _TREATMENT_FIELDS:
        raise ValueError("Feature Treatment supports only HOLE 2D or FILLET")
    field = _TREATMENT_FIELDS[feature_type]
    provided = set(params).intersection(_TREATMENT_FIELDS.values())
    if "clear_treatment" in params:
        if params["clear_treatment"] is not True or feature_type != "HOLE 2D" or provided:
            raise ValueError("clear_treatment=true requires HOLE 2D without a Treatment string")
        # The native setter removes this Feature's binding when the one mesh
        # parameter has a null value and immediate mesh application is disabled.
        value = None
    else:
        if provided != {field}:
            raise ValueError(f"{feature_type} requires only {field}")
        value = _treatment(params[field], field)
    clean = {
        "deck": deck,
        "part_id": part_id,
        "feature_type": feature_type,
        "feature_id": feature_id,
        field: value,
    }
    if applying:
        clean["expected_plan_sha256"] = native._validate_digest(
            params["expected_plan_sha256"], "expected_plan_sha256"
        )
        backup_path = params["backup_path"]
        if type(backup_path) is not str or not backup_path:
            raise ValueError("backup_path is required")
        clean["backup_path"] = backup_path
    return clean


def _member_key(reference):
    return reference["type"], reference["id"]


def _capture(state, base, deck, clean):
    """Bind one Feature's observable card/members to the complete current scope."""
    state.assert_main()
    context = volume._execution_context(state, deck)

    constructor = getattr(base, "FeatureHandler", None)
    if not callable(constructor):
        raise NotImplementedError("ANSA base.FeatureHandler is unavailable")
    part, part_reference = catalog._get_entity(
        base, deck, "ANSAPART", clean["part_id"]
    )
    handler = constructor([part])
    if not callable(getattr(handler, "get_features_of_part", None)):
        raise NotImplementedError("ANSA FeatureHandler.get_features_of_part is unavailable")
    if not callable(getattr(handler, "set_custom_treatment", None)):
        raise NotImplementedError("ANSA FeatureHandler.set_custom_treatment is unavailable")

    part_rows, entries = reads._inventory(
        base, deck, [(part, part_reference)], handler
    )
    if (
        len(part_rows) != 1
        or part_rows[0].get("query_status") != "ok"
        or part_rows[0].get("errors")
    ):
        raise RuntimeError("Part Feature inventory is incomplete")

    wanted = (clean["feature_type"], clean["feature_id"])
    matches = [entry for entry in entries if _member_key(entry[1]) == wanted]
    if len(matches) != 1:
        raise ValueError(
            "explicit Feature identity does not belong uniquely to the requested Part"
        )
    part_id, reference, feature = matches[0]
    if part_id != clean["part_id"] or catalog._entity_reference(base, deck, feature) != reference:
        raise RuntimeError("Feature identity or Part ownership changed while binding")
    if feature.ansa_type(deck) != clean["feature_type"]:
        raise ValueError("requested entity has a different native Feature type")

    card = volume._read_full_card(base, deck, feature, reference, "Feature")
    if clean["feature_type"] == "HOLE 2D" and card["fields"].get("Shape") != "Round":
        raise ValueError("HOLE 2D Treatment requires Shape='Round'")

    members = volume._collect(
        base, deck, "__ALL_ENTITIES__", container=feature
    )
    if not members:
        raise RuntimeError("Feature members are not readable")
    member_references = sorted((row[1] for row in members), key=_member_key)
    if len(member_references) > _MAX_MEMBERS:
        raise ValueError("Feature membership exceeds the 5000-member bound")
    if len({_member_key(row) for row in member_references}) != len(member_references):
        raise RuntimeError("Feature membership contains duplicate identities")
    if clean["feature_type"] == "FILLET":
        if sum(ref["type"] == "FACE" for ref in member_references) != 1:
            raise ValueError("FILLET row Treatment requires one direct FACE")
        attachment = reads._attached_shells(base, deck, part_id, members, _MAX_MEMBERS)
        if any(macro["shell_ids"] for macro in attachment["macro_sources"]):
            raise ValueError("FILLET row Treatment requires an unmeshed complete FACE macro")

    model_scope = native._capture_scope(base, deck)
    if model_scope.get("complete") is not True or model_scope.get("deck") != deck:
        raise RuntimeError("complete model CAD/FE scope is unavailable")
    scope_keys = {
        _member_key(row["entity"])
        for row in model_scope["entities"]
    }
    missing = sorted(set(map(_member_key, member_references)) - scope_keys)
    if missing:
        raise RuntimeError(
            "Feature members are absent from the complete CAD/FE scope: " + repr(missing[:8])
        )

    feature_record = {
        "part_id": part_id,
        "entity": reference,
        "card": card,
        "members": member_references,
    }
    if len(volume._encoded(feature_record)) > _MAX_FEATURE_RECORD_BYTES:
        raise ValueError("Feature card/members exceed the 256 KiB binding budget")

    counts = Counter(row["entity"]["type"] for row in model_scope["entities"])
    scope = {
        "complete": True,
        "entity_count": len(model_scope["entities"]),
        "types": dict(sorted(counts.items())),
        "sha256": _hash(model_scope),
    }
    binding = {
        "request": {
            "deck": clean["deck"],
            "part_id": clean["part_id"],
            "feature_type": clean["feature_type"],
            "feature_id": clean["feature_id"],
            **_requested(clean),
        },
        "context": context,
        "model_scope_sha256": scope["sha256"],
        "feature": feature_record,
    }
    volume._same_context(state, deck, context)
    return {
        "context": context,
        "scope": scope,
        "feature": feature_record,
        "plan_sha256": _hash(binding),
        "handler": handler,
        "feature_entity": feature,
    }


def _requested(clean):
    field = _TREATMENT_FIELDS[clean["feature_type"]]
    return {field: clean[field]}


def _result_base(clean, *, status, possible_effects):
    return {
        "ok": False,
        "status": status,
        "mode": "apply",
        "read_only": False,
        "api_called": False,
        "possible_effects": possible_effects,
        "recovery_required": possible_effects,
        "part_id": clean["part_id"],
        "feature_type": clean["feature_type"],
        "feature_id": clean["feature_id"],
        "requested_treatment": _requested(clean),
        "native_return": None,
        "apply_treatment": False,
        "binding_readback": "unknown",
        "treatment_parameters_verified": False,
        "mesh_generated": False,
        "cad_scope_verified": False,
        "fe_scope_verified": False,
        "post_batch_effect_verification_required": True,
        "errors": [],
        "warnings": [],
    }


def _finish(result):
    result["errors"] = [str(item)[:2048] for item in result["errors"][:16]]
    result["error"] = "; ".join(result["errors"])[:4096] or None
    return result


def plan(state, base, constants, params):
    clean = _normalize(params, applying=False)
    deck = catalog._deck(base, clean)
    native._check_nastran(constants, deck)
    prepared = _capture(state, base, deck, clean)
    return {
        "ok": True,
        "status": "planned",
        "mode": "plan",
        "read_only": True,
        "usable_for_mutation": False,
        "plan_sha256": prepared["plan_sha256"],
        "context": prepared["context"],
        "part_id": clean["part_id"],
        "feature_type": clean["feature_type"],
        "feature_id": clean["feature_id"],
        "requested_treatment": _requested(clean),
        "feature": prepared["feature"],
        "model_scope": prepared["scope"],
        "native_api": "FeatureHandler.set_custom_treatment",
        "apply_treatment": False,
        "binding_readback": "unknown",
        "treatment_parameters_verified": False,
        "mesh_generated": False,
        "post_batch_effect_verification_required": True,
        "warnings": [
            "Plan captures the current observable Feature scope only; "
            "Treatment parameters cannot yet be read back."
        ],
    }


def apply(state, base, constants, params):
    """Submit one native Treatment binding while keeping its effect unverified."""
    clean = _normalize(params, applying=True)
    deck = catalog._deck(base, clean)
    native._check_nastran(constants, deck)
    prepared = _capture(state, base, deck, clean)
    if prepared["plan_sha256"] != clean["expected_plan_sha256"]:
        raise ValueError(
            "Feature Treatment plan is stale: Feature identity, members, cards, "
            "complete CAD/FE scope, request, or model context changed"
        )

    backup_path, current_path, fingerprint = native._backup_preflight(base, clean)
    result = _result_base(clean, status="failed", possible_effects=True)
    result.update(
        plan_sha256=prepared["plan_sha256"],
        context=prepared["context"],
        feature=prepared["feature"],
        model_scope=prepared["scope"],
        native_api="FeatureHandler.set_custom_treatment",
    )

    try:
        volume._same_context(state, deck, prepared["context"])
        result["backup"] = native._verify_backup(
            base, constants, backup_path, current_path, fingerprint
        )
        refreshed = _capture(state, base, deck, clean)
        if refreshed["plan_sha256"] != prepared["plan_sha256"]:
            result["status"] = "stale"
            result["errors"].append(
                "Feature or complete CAD/FE scope changed after backup; "
                "the native Treatment call was not made"
            )
            return _finish(result)
        prepared = refreshed
    except Exception as exc:
        result.setdefault("backup", native._unconfirmed_backup(backup_path))
        result["errors"].append("backup or post-backup preflight: " + _error_text(exc))
        return _finish(result)

    requested = _requested(clean)
    result["api_called"] = True
    returned = None
    native_error = None
    try:
        returned = prepared["handler"].set_custom_treatment(
            prepared["feature_entity"], requested, apply_treatment=False
        )
    except Exception as exc:
        native_error = _error_text(exc)
        result["errors"].append("native set_custom_treatment: " + native_error)
        result["warnings"].append(
            "The native call raised after invocation. Its model effect is unknown; "
            "query the original task and inspect the model before any retry."
        )

    result["native_return"] = _native_return(returned)
    if native_error is not None:
        result["status"] = "unknown"
    elif returned is not None:
        result["status"] = "failed"
        result["errors"].append(
            "FeatureHandler.set_custom_treatment returned a value; expected None"
        )
        result["warnings"].append(
            "The native setter returned an unexpected value. It may still have "
            "applied an effect and must be reconciled before any retry."
        )
    else:
        result["status"] = "submitted_unverified"
        result["warnings"].append(_TREATMENT_WARNING)

    scope_verified = False
    context_verified = False
    try:
        volume._same_context(state, deck, prepared["context"])
        context_verified = True
    except Exception as exc:
        result["errors"].append("post-Treatment context: " + _error_text(exc))

    # Scope readback is attempted independently even after a native exception.
    result["post_scope_readback_attempted"] = True
    try:
        after = _capture(state, base, deck, clean)
        result["model_scope_after"] = after["scope"]
        result["feature_after"] = after["feature"]
        if after["scope"]["sha256"] != prepared["scope"]["sha256"]:
            raise RuntimeError("complete CAD/FE scope changed during Treatment submission")
        if (
            after["feature"]["entity"] != prepared["feature"]["entity"]
            or after["feature"]["members"] != prepared["feature"]["members"]
        ):
            raise RuntimeError("Feature identity or member scope changed during Treatment submission")
        scope_verified = context_verified
    except Exception as exc:
        result["errors"].append("post-Treatment scope protection: " + _error_text(exc))

    result["cad_scope_verified"] = scope_verified
    result["fe_scope_verified"] = scope_verified
    if native_error is not None or returned is not None:
        result["ok"] = False
        result["possible_effects"] = True
        result["recovery_required"] = True
    else:
        result["ok"] = scope_verified and not result["errors"]
        result["possible_effects"] = not scope_verified
        result["recovery_required"] = not scope_verified
    return _finish(result)


def execute(state, tool, params):
    state.assert_main()
    if tool not in _TOOLS:
        raise ValueError(f"unsupported Feature Treatment operation: {tool!r}")
    from ansa import base, constants

    if tool == "feature_treatment_plan":
        return plan(state, base, constants, params)
    return apply(state, base, constants, params)


__all__ = ["execute"]
