"""One-task Batch Mesh shell workflow built from the three native phases."""

from __future__ import annotations

import math
from ansa_mcp_shared.progress import mark
import time
from pathlib import Path
from typing import Any

from . import _params
from . import batchmesh_run as run
from . import batchmesh_session as session_params
from . import batchmesh_session_create as creation
from . import entity_catalog as catalog
from . import model_files
from . import structured_native as native
from . import volume_meshing as volume
from .structured_meshing import _bounded_operation_result


_ELEMENT_TYPES = {
    "mixed": "Mixed",
    "quad": "Quad",
    "tria": "Tria",
}
_TREATMENT_PARAMETERS = (
    "recognize_holes_2d",
    "treat_holes_2d",
    "recognize_holes_3d",
    "treat_holes_3d",
    "treat_fillets",
    "treat_chamfers",
    "treat_flanges_2d",
    "treat_stamps",
    "treat_special_perimeters",
)


def _elapsed_ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000.0, 3)


def _positive_length(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("target_length must be a finite positive number")
    return float(value)


def _base_parameters(clean: dict) -> dict[str, str]:
    parameters = {
        "bm_features_handling": "Keep",
        "existing_mesh_treatment": "Erase",
        "element_type": _ELEMENT_TYPES[clean["element_type"]],
        "target_element_length": format(clean["target_length"], ".15g"),
        "macro_perimeters": "Keep",
        "orientation_definition": "Keep",
    }
    parameters.update({name: "false" for name in _TREATMENT_PARAMETERS})
    parameters["stamps_apply_dm_representation"] = "off"
    return parameters


def _normalize(params: dict, base: Any, applying: bool) -> dict:
    required = (
        "deck",
        "name",
        "part_ids",
        "target_length",
        "element_type",
        "time_limit_minutes",
    )
    optional = ("allow_target_topology_changes",)
    if applying:
        optional += ("expected_plan_sha256", "backup_path")
    params = _params(params, required, optional)
    element_type = params["element_type"]
    if type(element_type) is not str or element_type not in _ELEMENT_TYPES:
        raise ValueError("element_type must be mixed, quad or tria in lower case")
    topology_changes = params.get("allow_target_topology_changes", False)
    if type(topology_changes) is not bool:
        raise ValueError("allow_target_topology_changes must be a boolean")
    limit = params["time_limit_minutes"]
    if type(limit) is not int or not 1 <= limit <= 60:
        raise ValueError("time_limit_minutes must be an integer from 1 to 60")
    clean = {
        "deck": catalog._deck(base, params),
        "name": creation._name(params["name"]),
        "part_ids": sorted(
            native._id_list(params["part_ids"], "part_ids", run._MAX_PARTS)
        ),
        "target_length": _positive_length(params["target_length"]),
        "element_type": element_type,
        "allow_target_topology_changes": topology_changes,
        "time_limit_minutes": limit,
        "allow_chamfer_sharpen": False,
        "allow_chamfer_split": False,
    }
    if applying:
        native._validate_digest(
            params["expected_plan_sha256"], "expected_plan_sha256"
        )
        if type(params["backup_path"]) is not str or not params["backup_path"]:
            raise ValueError("backup_path is required for apply")
        clean["expected_plan_sha256"] = params["expected_plan_sha256"]
        clean["backup_path"] = params["backup_path"]
    return clean


def _selected_existing_sessions(sessions: dict, part_ids: list[int]) -> list[dict]:
    selected = set(part_ids)
    rows = []
    for session_id, row in sessions.items():
        members = sorted(
            ref["id"]
            for ref in row["members"]
            if ref["type"] == "ANSAPART" and ref["id"] in selected
        )
        if members:
            rows.append(
                {
                    "session_id": session_id,
                    "session_name": row["card"]["fields"].get("Name"),
                    "part_ids": members,
                }
            )
    return sorted(rows, key=lambda item: item["session_id"])


def _capture(
    state: Any,
    base: Any,
    mesh: Any,
    batchmesh: Any,
    clean: dict,
) -> dict:
    started = time.monotonic()
    request = {
        key: clean[key]
        for key in (
            "deck",
            "name",
            "part_ids",
            "target_length",
            "element_type",
            "allow_target_topology_changes",
            "time_limit_minutes",
        )
    }
    workspace = run._workspace(state)
    try:
        inventory = creation._capture(
            state,
            base,
            clean["deck"],
            batchmesh,
            {"name": clean["name"], "part_ids": clean["part_ids"]},
        )
        existing_sessions = _selected_existing_sessions(
            inventory["sessions"], clean["part_ids"]
        )
        parameters = _base_parameters(clean)
        model = run._model_snapshot(
            base, mesh, clean["deck"], clean["part_ids"]
        )
        preconditions = {
            **run._validate_part_scope(clean["part_ids"], model),
            "enabled_feature_treatments": [],
            "allow_target_topology_changes": clean["allow_target_topology_changes"],
            "features_handling": "Keep",
            "mesh_treatment": "Erase",
        }
        globals_ = run._global_snapshot(base, mesh, workspace, state)
        current_path = volume._database_name(base)
        fingerprint = model_files._fingerprint(Path(current_path))
        binding = {
            "request": request,
            "context": inventory["context"],
            "sessions": inventory["sessions"],
            "groups": inventory["groups"],
            "scope_sha256": native._hash(model["scope"]),
            "target_signature": sorted(
                (key, model["parts"]["signatures"][key])
                for key in model["selected_part_keys"]
            ),
            "parameters": parameters,
            "global_mesh_params_sha256": globals_["mesh_params"]["sha256"],
            "global_quality_sha256": globals_["quality"]["sha256"],
            "source_path": current_path,
            "source_fingerprint": fingerprint,
        }
        return {
            "workspace": workspace,
            "context": inventory["context"],
            "sessions": inventory["sessions"],
            "groups": inventory["groups"],
            "creation_inventory": inventory,
            "model": model,
            "preconditions": preconditions,
            "parameters": parameters,
            "globals": globals_,
            "source_path": current_path,
            "source_fingerprint": fingerprint,
            "existing_sessions": existing_sessions,
            "plan_sha256": native._hash(binding),
            "preflight_ms": _elapsed_ms(started),
        }
    except Exception:
        try:
            run._cleanup_workspace(workspace)
        except Exception:
            pass
        raise


def _public_plan(prepared: dict, clean: dict) -> dict:
    faces = sorted(
        {
            face_id
            for part in prepared["preconditions"]["parts"]
            for face_id in part["face_ids"]
        }
    )
    return {
        "ok": True,
        "status": "planned",
        "mode": "plan",
        "read_only": True,
        "usable_for_mutation": False,
        "plan_sha256": prepared["plan_sha256"],
        "context": prepared["context"],
        "session_id": None,
        "session_name": clean["name"],
        "part_ids": clean["part_ids"],
        "existing_sessions": prepared["existing_sessions"],
        "target_length": clean["target_length"],
        "element_type": clean["element_type"],
        "native_element_type": _ELEMENT_TYPES[clean["element_type"]],
        "allow_target_topology_changes": clean[
            "allow_target_topology_changes"
        ],
        "time_limit_minutes": clean["time_limit_minutes"],
        "feature_treatment_policy": "disabled",
        "baseline_parameters": prepared["parameters"],
        "preconditions": prepared["preconditions"],
        "target_face_count": len(faces),
        "scope": {
            "complete": True,
            "sha256": native._hash(prepared["model"]["scope"]),
            "entity_count": len(prepared["model"]["scope"]["entities"]),
            "target_entity_count": len(prepared["model"]["target_keys"]),
            "outside_entity_count": len(prepared["model"]["outside_keys"]),
        },
        "native_steps": [
            "GetNewSession",
            "AddPartToSession",
            "SetSessionParameters",
            "RunSession",
        ],
        "native_run_calls_planned": 1,
        "backup_required": True,
        "mesh_generated": False,
        "quality_status": "not_evaluated",
        "engineering_validation": "not_evaluated",
        "timings_ms": {"preflight": prepared["preflight_ms"]},
    }


def _cleanup_preflight(
    workspaces: list[Path],
    result: dict,
) -> None:
    errors = []
    for workspace in dict.fromkeys(workspaces):
        try:
            run._cleanup_workspace(workspace)
        except Exception as exc:
            errors.append(native._error_text(exc))
    result["artifacts_cleaned"] = not errors
    if errors:
        result["artifact_cleanup_errors"] = errors


def _final_inventory_audit(
    base: Any,
    deck: int,
    batchmesh: Any,
    prepared: dict,
    clean: dict,
    result: dict,
) -> None:
    if result["session_id"] is None or not result["creation_attempted"]:
        return
    try:
        sessions, groups = creation._inventory(base, deck, batchmesh)
        audit = {
            "errors": [],
            "creation_attempted": True,
            "session_id": result["session_id"],
        }
        creation._audit_inventory(
            prepared,
            sessions,
            groups,
            result["session_id"],
            {"name": clean["name"], "part_ids": clean["part_ids"]},
            audit,
        )
        result["inventory_readback"] = {
            key: audit.get(key)
            for key in (
                "membership_verified",
                "existing_batch_items_unchanged",
                "batch_inventory_changed",
                "group_id",
                "companion_session_id",
            )
        }
        result["inventory_verified"] = not audit["errors"]
        result["errors"].extend(audit["errors"])
    except Exception as exc:
        result["inventory_verified"] = False
        result["errors"].append(
            "final Batch inventory readback: " + native._error_text(exc)
        )


def _stage_summary(stage: dict, keys: tuple[str, ...]) -> dict:
    return {
        "ok": stage.get("ok") is True,
        **{key: stage.get(key) for key in keys if key in stage},
        "errors": list(stage.get("errors", [])),
    }


def _apply(
    state: Any,
    base: Any,
    mesh: Any,
    batchmesh: Any,
    constants: Any,
    clean: dict,
    prepared: dict,
) -> dict:
    started = time.monotonic()
    result = {
        "ok": False,
        "mode": "apply",
        "status": "failed",
        "partial": False,
        "failed_stage": None,
        "read_only": False,
        "deck": clean["deck"],
        "session_id": None,
        "session_name": clean["name"],
        "part_ids": clean["part_ids"],
        "existing_sessions": prepared["existing_sessions"],
        "target_length": clean["target_length"],
        "element_type": clean["element_type"],
        "native_element_type": _ELEMENT_TYPES[clean["element_type"]],
        "allow_target_topology_changes": clean[
            "allow_target_topology_changes"
        ],
        "time_limit_minutes": clean["time_limit_minutes"],
        "plan_sha256": prepared["plan_sha256"],
        "api_called": False,
        "creation_attempted": False,
        "configuration_attempted": False,
        "native_run_attempted": False,
        "native_run_calls": 0,
        "native_return": None,
        "forcing_mesh_ids": [],
        "mesh_generated": False,
        "coverage_complete": False,
        "face_coverage": {
            "complete": False,
            "face_count": 0,
            "covered_face_count": 0,
            "unmapped_element_count": 0,
            "faces": [],
        },
        "element_type_counts": {},
        "new_element_count": 0,
        "new_node_count": 0,
        "new_element_ids": [],
        "new_node_ids": [],
        "target_geometry_verified": False,
        "geometry_status": "not_evaluated",
        "scope_verified": False,
        "outside_scope_verified": False,
        "context_verified": False,
        "configuration_verified": False,
        "inventory_verified": False,
        "source_file_verified": False,
        "possible_effects": False,
        "recovery_required": False,
        "retry_safe": False,
        "quality_status": "not_evaluated",
        "engineering_validation": "not_evaluated",
        "stages": {},
        "errors": [],
        "timings_ms": {"preflight": prepared["preflight_ms"]},
    }
    workspaces = [prepared["workspace"]]
    current_path = prepared["source_path"]
    fingerprint = prepared["source_fingerprint"]
    run_result = None
    try:
        volume._same_context(state, clean["deck"], prepared["context"])
        mark(state, "backup")
        backup_started = time.monotonic()
        try:
            backup_path, current_path, fingerprint = (
                native._backup_preflight(base, clean)
            )
            backup_receipt = native._verify_backup(
                base,
                constants,
                backup_path,
                current_path,
                fingerprint,
            )
            result["backup"] = backup_receipt
        finally:
            result["timings_ms"]["backup"] = _elapsed_ms(backup_started)
        volume._same_context(state, clean["deck"], prepared["context"])
        recheck_started = time.monotonic()
        after_backup = _capture(state, base, mesh, batchmesh, clean)
        workspaces.append(after_backup["workspace"])
        if after_backup["plan_sha256"] != prepared["plan_sha256"]:
            raise RuntimeError(
                "Batch Mesh shell plan changed after backup; no Session was created"
            )
        prepared = after_backup
        result["timings_ms"]["post_backup_preflight"] = _elapsed_ms(
            recheck_started
        )

        creation_timings = {}
        creation_result = creation._apply(
            state,
            base,
            clean["deck"],
            batchmesh,
            constants,
            prepared["creation_inventory"],
            {"name": clean["name"], "part_ids": clean["part_ids"]},
            clean,
            prepared_verified=True,
            backup_receipt=backup_receipt,
            current_path=current_path,
            fingerprint=fingerprint,
            timings=creation_timings,
        )
        result["creation_attempted"] = creation_result["creation_attempted"]
        result["session_id"] = creation_result["session_id"]
        result["api_called"] = result["api_called"] or creation_result.get(
            "creation_attempted", False
        )
        result["timings_ms"]["session_create"] = creation_timings.get(
            "session_create", 0.0
        )
        result["timings_ms"]["creation_readback"] = creation_timings.get(
            "readback", 0.0
        )
        result["stages"]["session_create"] = _stage_summary(
            creation_result,
            ("session_id", "member_part_ids", "membership_verified"),
        )
        if creation_result.get("ok") is not True:
            result["failed_stage"] = "session_create"
            result["errors"].extend(creation_result.get("errors", []))
            raise RuntimeError("Session creation did not pass guarded readback")

        config_clean = {
            "deck": clean["deck"],
            "session_id": result["session_id"],
            "parameters": session_params._parameters(
                _base_parameters(clean)
            ),
        }
        config_prepared = session_params._prepare(
            state, base, batchmesh, config_clean
        )
        config_timings = {}
        config_result = session_params._apply_prepared(
            state,
            base,
            clean["deck"],
            batchmesh,
            constants,
            config_prepared,
            config_prepared["requested_parameters"],
            config_clean,
            clean,
            prepared_verified=True,
            backup_receipt=backup_receipt,
            timings=config_timings,
        )
        result["configuration_attempted"] = True
        result["api_called"] = True
        result["timings_ms"]["session_config"] = config_timings.get(
            "session_config", 0.0
        )
        result["timings_ms"]["configuration_readback"] = config_timings.get(
            "readback", 0.0
        )
        result["stages"]["session_config"] = _stage_summary(
            config_result,
            ("parameters_verified", "scope_verified", "context_verified"),
        )
        if config_result.get("ok") is not True:
            result["failed_stage"] = "session_config"
            result["errors"].extend(config_result.get("errors", []))
            raise RuntimeError(
                "Session configuration did not pass guarded readback"
            )

        run_clean = {
            "deck": clean["deck"],
            "session_id": result["session_id"],
            "part_ids": clean["part_ids"],
            "time_limit_minutes": clean["time_limit_minutes"],
            "allow_target_topology_changes": clean[
                "allow_target_topology_changes"
            ],
            "allow_chamfer_sharpen": False,
            "allow_chamfer_split": False,
        }
        run_preflight_started = time.monotonic()
        run_prepared = run._capture_plan(
            state, base, mesh, batchmesh, run_clean
        )
        result["timings_ms"]["run_preflight"] = _elapsed_ms(
            run_preflight_started
        )
        result["run_plan_sha256"] = run_prepared["plan_sha256"]
        if run_prepared["session"]["active"] is not True:
            raise ValueError(
                "new Batch Mesh Session is inactive; RunSession was not called"
            )
        run_timings = {}
        run_result = run._apply_prepared(
            state,
            base,
            mesh,
            batchmesh,
            constants,
            run_prepared,
            run_clean,
            clean,
            prepared_verified=True,
            backup_receipt=backup_receipt,
            timings=run_timings,
        )
        result["native_run_attempted"] = run_result.get("api_called") is True
        result["native_run_calls"] = int(result["native_run_attempted"])
        for key in (
            "native_return",
            "forcing_mesh_ids",
            "mesh_generated",
            "element_type_counts",
            "new_element_count",
            "new_element_ids",
            "new_node_count",
            "new_node_ids",
            "face_coverage",
            "coverage_complete",
            "target_geometry_verified",
            "geometry_status",
            "target_topology_changed",
            "target_topology_changes",
            "scope_verified",
            "outside_scope_verified",
            "context_verified",
            "configuration_verified",
        ):
            if key in run_result:
                result[key] = run_result[key]
        result["timings_ms"]["native_run_session"] = run_timings.get(
            "native_run_session", 0.0
        )
        result["timings_ms"]["readback"] = run_timings.get("readback", 0.0)
        result["timings_ms"]["restore"] = run_timings.get("restore", 0.0)
        result["stages"]["native_run"] = _stage_summary(
            run_result,
            (
                "status",
                "native_return",
                "mesh_generated",
                "coverage_complete",
            ),
        )
        if run_result.get("ok") is not True:
            result["failed_stage"] = "native_run"
            result["errors"].extend(run_result.get("errors", []))
    except Exception as exc:
        result["errors"].append(native._error_text(exc))
        if result["failed_stage"] is None:
            result["failed_stage"] = (
                "backup" if "backup" not in result else "preflight"
            )
    finally:
        _final_inventory_audit(
            base,
            clean["deck"],
            batchmesh,
            prepared,
            clean,
            result,
        )
        try:
            result["source_file_verified"] = (
                model_files._same_path(
                    Path(current_path), volume._database_name(base)
                )
                and catalog._strict_equal(
                    fingerprint,
                    model_files._fingerprint(Path(current_path)),
                )
            )
            if not result["source_file_verified"]:
                result["errors"].append(
                    "current database path or source file changed"
                )
        except Exception as exc:
            result["source_file_verified"] = False
            result["errors"].append(
                "source file readback: " + native._error_text(exc)
            )
        _cleanup_preflight(workspaces, result)

    if run_result is not None and not result["coverage_complete"]:
        result["errors"].append(
            "one or more target FACE macros lack uniquely owned new shell elements"
        )
        if result["failed_stage"] is None:
            result["failed_stage"] = "readback"

    clean_success = (
        run_result is not None
        and run_result.get("ok") is True
        and result["coverage_complete"]
        and result["inventory_verified"]
        and result["source_file_verified"]
        and not result["errors"]
        and result["native_run_calls"] == 1
    )
    if clean_success:
        result["ok"] = True
        result["status"] = "succeeded"
        result["failed_stage"] = None
    elif result["mesh_generated"]:
        result["status"] = "partial"
        result["partial"] = True
        if result["failed_stage"] is None:
            result["failed_stage"] = "readback"
    else:
        result["status"] = "failed"

    result["possible_effects"] = bool(
        result["creation_attempted"]
        or result["configuration_attempted"]
        or result["native_run_attempted"]
    )
    result["recovery_required"] = bool(
        not result["ok"]
        or result["partial"]
        or not result["configuration_verified"]
        or not result["inventory_verified"]
        or not result["source_file_verified"]
    )
    result["retry_safe"] = False
    result["new_element_ids"] = result["new_element_ids"][:2000]
    result["new_node_ids"] = result["new_node_ids"][:2000]
    result["error"] = "; ".join(
        dict.fromkeys(result["errors"])
    )[:4096] or None
    result["timings_ms"]["total"] = _elapsed_ms(started)
    return _bounded_operation_result(state, clean["deck"], result)


def execute(state: Any, tool: str, params: dict) -> dict:
    """Plan or execute the fixed whole-Part Batch Mesh shell workflow."""
    state.assert_main()
    if tool not in {"batchmesh_shell_plan", "batchmesh_shell_apply"}:
        raise ValueError("unsupported Batch Mesh shell operation")
    from ansa import base, batchmesh, constants, mesh

    applying = tool == "batchmesh_shell_apply"
    clean = _normalize(params, base, applying)
    prepared = _capture(state, base, mesh, batchmesh, clean)
    if not applying:
        try:
            return _public_plan(prepared, clean)
        finally:
            run._cleanup_workspace(prepared["workspace"])
    if prepared["plan_sha256"] != clean["expected_plan_sha256"]:
        run._cleanup_workspace(prepared["workspace"])
        raise ValueError(
            "Batch Mesh shell plan is stale or the model changed"
        )
    return _apply(
        state,
        base,
        mesh,
        batchmesh,
        constants,
        clean,
        prepared,
    )


__all__ = ["execute"]
