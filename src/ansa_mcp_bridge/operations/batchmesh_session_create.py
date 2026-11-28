"""Guarded creation of one native Batch Mesh Session and its Part membership."""

from pathlib import Path
import time

from . import _params
from . import batchmesh_session as existing
from . import entity_catalog as catalog
from . import model_files
from . import structured_native as native
from . import volume_meshing as volume
from .structured_meshing import _bounded_operation_result


GROUP_TYPE = "BATCH_MESH_SESSION_GROUP"
DEFAULT_SESSION = "Default_Session"


def _name(value):
    if (
        type(value) is not str
        or not 1 <= len(value) <= 128
        or value != value.strip()
        or any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in value)
    ):
        raise ValueError("name must contain 1–128 characters without edge whitespace or controls")
    if value.casefold() == DEFAULT_SESSION.casefold():
        raise ValueError("Default_Session is reserved for the native companion Session")
    return value


def _references(base, deck, items, label, entity_type=None):
    if type(items) not in (list, tuple):
        raise RuntimeError(f"{label} did not return an entity list")
    refs = [catalog._entity_reference(base, deck, item, entity_type) for item in items]
    return sorted(refs, key=lambda ref: (ref["type"], ref["id"]))


def _inventory(base, deck, batchmesh):
    sessions = {}
    for entity, ref in volume._collect(
        base, deck, existing.SESSION_TYPE, expected_type=existing.SESSION_TYPE
    ):
        card = volume._read_full_card(
            base, deck, entity, ref, "Batch Mesh Session",
            required_fields=("Name", GROUP_TYPE),
        )
        sessions[ref["id"]] = {
            "card": card,
            "members": _references(
                base, deck, batchmesh.GetPartsFromSession(entity), "GetPartsFromSession"
            ),
            "parameters": existing._read_native(batchmesh, entity, existing.PARAMETER_NAMES),
        }

    groups = {}
    for entity, ref in volume._collect(base, deck, GROUP_TYPE, expected_type=GROUP_TYPE):
        groups[ref["id"]] = {
            "card": volume._read_full_card(base, deck, entity, ref, "Batch Mesh group"),
            "sessions": _references(
                base, deck, batchmesh.GetSessionsFromMeshingScenario(entity),
                "GetSessionsFromMeshingScenario",
            ),
            "members": _references(
                base, deck, batchmesh.GetPartsFromMeshingScenario(entity),
                "GetPartsFromMeshingScenario",
            ),
        }
    return sessions, groups


def _capture(state, base, deck, batchmesh, request):
    context = volume._execution_context(state, deck)
    sessions, groups = _inventory(base, deck, batchmesh)
    if any(row["card"]["fields"]["Name"].casefold() == request["name"].casefold()
           for row in sessions.values()):
        raise ValueError("a Batch Mesh Session with that name already exists")
    parts = [
        catalog._get_entity(base, deck, "ANSAPART", part_id)[0]
        for part_id in request["part_ids"]
    ]
    scope = native._capture_scope(base, deck)
    return {
        "context": context,
        "sessions": sessions,
        "groups": groups,
        "parts": parts,
        "scope": scope,
        "plan_sha256": existing._hash({
            "request": request,
            "context": context,
            "sessions": sessions,
            "groups": groups,
            "model_scope_sha256": existing._hash(scope),
        }),
    }


def _audit_inventory(before, sessions, groups, session_id, request, result):
    new_sessions = sorted(sessions.keys() - before["sessions"].keys())
    new_groups = sorted(groups.keys() - before["groups"].keys())
    result["created_sessions"] = [
        {"card": sessions[key]["card"], "members": sessions[key]["members"]}
        for key in new_sessions
    ]
    result["created_groups"] = [groups[key] for key in new_groups]
    result["batch_inventory_changed"] = sessions != before["sessions"] or groups != before["groups"]
    result["existing_batch_items_unchanged"] = (
        all(sessions.get(key) == row for key, row in before["sessions"].items())
        and all(groups.get(key) == row for key, row in before["groups"].items())
    )
    if not result["existing_batch_items_unchanged"]:
        result["errors"].append("existing Batch Mesh Sessions or groups changed")
    if not result["creation_attempted"]:
        return
    if session_id not in new_sessions or len(new_sessions) != 2 or len(new_groups) != 1:
        result["errors"].append("native creation did not yield the expected Session, companion and group")
        return
    session = sessions[session_id]
    companion_id = next(key for key in new_sessions if key != session_id)
    companion = sessions[companion_id]
    group_id = new_groups[0]
    group = groups[group_id]
    result["group_id"] = group_id
    result["companion_session_id"] = companion_id
    result["session_card"] = session["card"]
    result["member_part_ids"] = [
        ref["id"] for ref in session["members"] if ref["type"] == "ANSAPART"
    ]
    deck = session["card"]["entity"]["deck"]
    expected_members = [
        {"deck": deck, "type": "ANSAPART", "id": key} for key in request["part_ids"]
    ]
    result["membership_verified"] = session["members"] == expected_members
    if not result["membership_verified"]:
        result["errors"].append("Session member readback differs from requested Parts")
    expected_sessions = [
        {"deck": deck, "type": existing.SESSION_TYPE, "id": key} for key in new_sessions
    ]
    if (
        session["card"]["fields"]["Name"] != request["name"]
        or companion["card"]["fields"]["Name"] != DEFAULT_SESSION
        or companion["members"]
        or session["card"]["fields"][GROUP_TYPE] != group_id
        or companion["card"]["fields"][GROUP_TYPE] != group_id
        or group["sessions"] != expected_sessions
        or group["members"] != expected_members
    ):
        result["errors"].append("new Session name or native group/companion readback differs")


def _apply(
    state,
    base,
    deck,
    batchmesh,
    constants,
    before,
    request,
    params,
    *,
    prepared_verified=False,
    backup_receipt=None,
    current_path=None,
    fingerprint=None,
    timings=None,
):
    """Apply one creation plan, optionally sharing an already verified backup."""
    started = time.monotonic()
    plan = {
        **request,
        "plan_sha256": before["plan_sha256"],
        "mesh_generated": False,
    }
    result = {
        **plan, "ok": False, "mode": "apply", "read_only": False,
        "session_id": None, "assignments": [], "errors": [],
        "creation_attempted": False, "membership_verified": False,
        "scope_verified": False, "context_verified": False, "source_file_verified": False,
    }
    if timings is not None:
        result["timings_ms"] = timings
    errors = result["errors"]
    backup_path = params.get("backup_path")
    try:
        volume._same_context(state, deck, before["context"])
        if prepared_verified:
            if backup_receipt is None or current_path is None or fingerprint is None:
                raise ValueError("shared verified backup evidence is incomplete")
            result["backup"] = backup_receipt
        else:
            backup_started = time.monotonic()
            try:
                backup_path, current_path, fingerprint = native._backup_preflight(base, params)
                result["backup"] = native._verify_backup(
                    base, constants, backup_path, current_path, fingerprint
                )
            finally:
                if timings is not None:
                    timings["backup"] = round((time.monotonic() - backup_started) * 1000.0, 3)
            volume._same_context(state, deck, before["context"])
            after_backup = _capture(state, base, deck, batchmesh, request)
            if after_backup["plan_sha256"] != before["plan_sha256"]:
                raise RuntimeError("Batch Mesh Session creation preconditions changed after backup")
            before = after_backup
            volume._same_context(state, deck, before["context"])
        result["creation_attempted"] = True
        session = batchmesh.GetNewSession(request["name"])
        ref = catalog._entity_reference(base, deck, session, existing.SESSION_TYPE)
        if ref["id"] in before["sessions"]:
            raise RuntimeError("GetNewSession returned an existing Session")
        result["session_id"] = ref["id"]
        session, _ = catalog._get_entity(base, deck, existing.SESSION_TYPE, ref["id"])
        card = volume._read_full_card(
            base, deck, session, ref, "new Batch Mesh Session", required_fields=("Name",)
        )
        if card["fields"]["Name"] != request["name"]:
            raise RuntimeError("GetNewSession returned a Session with an unexpected name")
        if existing._member_part_ids(base, deck, session, batchmesh):
            raise RuntimeError("new Batch Mesh Session already has members")
        for part_id, part in zip(request["part_ids"], before["parts"], strict=True):
            assignment = {"part_id": part_id, "native_return": None}
            result["assignments"].append(assignment)
            status = batchmesh.AddPartToSession(part, session)
            if type(status) is not int:
                raise RuntimeError(f"AddPartToSession for Part {part_id} returned a non-integer status")
            assignment["native_return"] = status
            if status != 1:
                raise RuntimeError(f"AddPartToSession for Part {part_id} returned {status}")
    except Exception as exc:
        errors.append(native._error_text(exc))
        if "backup" not in result:
            result["backup"] = native._unconfirmed_backup(backup_path)

    readback_started = time.monotonic()
    try:
        volume._same_context(state, deck, before["context"])
        result["context_verified"] = True
        sessions, groups = _inventory(base, deck, batchmesh)
        _audit_inventory(before, sessions, groups, result["session_id"], request, result)
        result["scope_verified"] = native._capture_scope(base, deck) == before["scope"]
        if not result["scope_verified"]:
            errors.append("CAD/FE or other non-Batch model entities changed")
        result["source_file_verified"] = (
            model_files._same_path(current_path, volume._database_name(base))
            and catalog._strict_equal(fingerprint, model_files._fingerprint(Path(current_path)))
        )
        if not result["source_file_verified"]:
            errors.append("current database path or source file changed")
    except Exception as exc:
        errors.append("post-operation readback: " + native._error_text(exc))
    finally:
        if timings is not None:
            timings["session_create"] = round((time.monotonic() - started) * 1000.0, 3)
            timings["readback"] = round((time.monotonic() - readback_started) * 1000.0, 3)

    result["ok"] = not errors and result["membership_verified"]
    result["possible_effects"] = not result["ok"] and (
        result["creation_attempted"]
        or result.get("batch_inventory_changed") is not False
        or not (result["scope_verified"] and result["context_verified"] and result["source_file_verified"])
    )
    result["recovery_required"] = result["possible_effects"]
    result["error"] = "; ".join(errors)[:4096] or None
    return _bounded_operation_result(state, deck, result)


def execute(state, tool, params):
    state.assert_main()
    from ansa import base, batchmesh, constants

    applying = tool == "batchmesh_session_create_apply"
    required = ("deck", "name", "part_ids")
    _params(params, required + (("expected_plan_sha256", "backup_path") if applying else ()))
    deck = catalog._deck(base, params)
    request = {
        "name": _name(params["name"]),
        "part_ids": sorted(native._id_list(params["part_ids"], "part_ids", 1000)),
    }
    if applying:
        native._validate_digest(params["expected_plan_sha256"], "expected_plan_sha256")

    before = _capture(state, base, deck, batchmesh, request)
    plan = {
        **request,
        "plan_sha256": before["plan_sha256"],
        "mesh_generated": False,
    }
    if not applying:
        return {
            **plan, "ok": True, "mode": "plan", "read_only": True,
            "context": before["context"],
            "native_effect": "new_session_with_part_members_and_native_group_and_companion",
        }

    if plan["plan_sha256"] != params["expected_plan_sha256"]:
        raise ValueError("Batch Mesh Session creation plan is stale or request/model changed")
    return _apply(
        state, base, deck, batchmesh, constants, before, request, params,
    )
