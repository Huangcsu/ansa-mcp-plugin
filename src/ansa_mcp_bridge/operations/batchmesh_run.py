"""受控运行既有 Batch Mesh Session，并独立核对配置与模型范围。"""

from __future__ import annotations

import math
from ansa_mcp_shared.progress import mark
import os
import re
import stat
import time
import uuid
from pathlib import Path
from typing import Any

from ..deck_adapter import mesh_cards
from . import batchmesh_session as session_params
from . import entity_catalog as catalog
from . import inspection
from . import meshing
from . import meshing_context
from . import quality_options
from . import structured_native as native
from . import volume_meshing as volume


_MAX_PARTS = 1000
_TRUE_VALUES = frozenset({"true", "yes", "on", "1"})
_BOOLEAN_VALUES = _TRUE_VALUES | {"false", "no", "off", "0"}
_CHAMFER_MODES = frozenset({"off", "sharpen", "split"})
_FEATURE_FAMILIES = {
    "treat_holes_2d": "hole_2d",
    "treat_holes_3d": "hole_3d",
    "treat_fillets": "fillet",
    "treat_chamfers": "chamfer",
    "treat_stamps": "stamp",
}
_FEATURE_FLAGS = (*_FEATURE_FAMILIES, "treat_flanges_2d", "treat_special_perimeters")
_PART_NORMALIZED_FIELDS = frozenset(
    (*native._PART_DERIVED_FIELDS, *native._PART_AGGREGATE_FIELDS)
)
_TARGET_TOPOLOGY_TYPES = frozenset(
    {"FACE", "CONS", "CURVE", "HOT POINT", "FE PERIMETER", "FILLET", "CHAMFER", "HOLE 2D"}
)
_SUPPORTED_ELEMENTS = frozenset({"Tria", "Trias", "Quad", "Quads", "Mixed"})
_SHELL_TYPES = frozenset({"SHELL", "ELEMENT_SHELL"})
_ELEMENT_TYPES = frozenset(
    {
        *_SHELL_TYPES,
        "SOLID",
        "ELEMENT_SOLID",
        "TRIA",
        "TRIA3",
        "TRIA6",
        "QUAD",
        "QUAD4",
        "QUAD8",
        "TETRA",
        "CTETRA",
        "HEXA",
        "CHEXA",
        "PENTA",
        "CPENTA",
        "PYRAMID",
        "CPYRAM",
        "RBE2",
        "RBE3",
    }
)
_DEFEATURING = re.compile(
    r"\bdefeaturing\b\s*(?:=|\|\||:)\s*(?:true|yes|on|1)\b",
    re.IGNORECASE,
)


def _params(value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    return inspection._params(value, required, optional)


def _single_native(value: Any, label: str) -> str:
    if type(value) is list and len(value) == 1:
        value = value[0]
    if type(value) is not str or not value.strip():
        raise ValueError(f"{label} must be a non-empty native string")
    return value.strip()


def _flag(value: Any, label: str) -> bool:
    return _single_native(value, label).casefold() in _TRUE_VALUES


def _treatment_rows(parameters: dict, export_text: str, key: str) -> tuple[list[str], list[str]]:
    value = parameters.get(key)
    native_rows = value if type(value) is list else [value]
    export_rows = []
    for line in export_text.splitlines():
        keyword, separator, row = line.partition("=")
        if separator and keyword.strip().casefold() == key:
            export_rows.append(row.strip())
    return [row for row in native_rows if type(row) is str], export_rows


def _chamfer_defeaturing_option(row: str) -> str | None:
    reference, *tokens = row.split("||")
    if not reference.strip().isdecimal():
        return None
    try:
        fields = session_params._compound_fields(tokens)
    except ValueError:
        return None
    if fields.get("defeaturing", "").casefold() not in _TRUE_VALUES:
        return None
    return fields.get("defeaturing_option", "").casefold() or None


def _enabled_defeaturing(
    parameters: dict,
    export_text: str,
    *,
    allow_chamfer_sharpen: bool = False,
    allow_chamfer_split: bool = False,
) -> str | None:
    allowed_chamfer_options = {"off"}
    if allow_chamfer_sharpen:
        allowed_chamfer_options.add("sharpen")
    if allow_chamfer_split:
        allowed_chamfer_options.add("split")
    for flag_name, family in _FEATURE_FAMILIES.items():
        if not _flag(parameters.get(flag_name), flag_name):
            continue
        native_rows, export_rows = _treatment_rows(parameters, export_text, "treatment_" + family)
        rows = native_rows + export_rows
        for row in rows:
            if not _DEFEATURING.search(row):
                continue
            if family == "chamfer" and _chamfer_defeaturing_option(row) in allowed_chamfer_options:
                continue
            return family
    return None


def _verified_chamfer_modes(parameters: dict, export_text: str) -> set[str]:
    exported = {
        key: _treatment_rows(parameters, export_text, key)[1]
        for key in ("treat_chamfers", "rule_chamfer", "treatment_chamfer")
    }
    if not _flag(parameters["treat_chamfers"], "treat_chamfers") or not _flag(
        exported["treat_chamfers"], "exported treat_chamfers",
    ):
        raise ValueError("chamfer authorization requires enabled treatment in the Session readback and export")

    binding = session_params._rule_group_binding(parameters, "chamfer")
    if binding != session_params._rule_group_binding(exported, "chamfer"):
        raise ValueError("native chamfer rules differ between the Session readback and export")
    rules, _unused = binding
    modes = set()
    defaults = 0
    for filters, _reference, treatment in rules:
        default = filters.get("default", "").casefold()
        active = filters.get("active", "").casefold()
        defeaturing = treatment.get("defeaturing", "").casefold()
        option = treatment.get("defeaturing_option", "").casefold()
        if {default, active, defeaturing} - _BOOLEAN_VALUES:
            raise ValueError("unreadable native chamfer rule or Treatment flag")
        defaults += default in _TRUE_VALUES
        if defeaturing in _TRUE_VALUES:
            if option not in _CHAMFER_MODES:
                raise ValueError("unreadable native chamfer defeaturing option")
            if active in _TRUE_VALUES:
                modes.add(option)
    if defaults != 1:
        raise ValueError("chamfer authorization requires one readable native Default rule")
    return modes


def _validate_hole_3d_run(
    parameters: dict, export_text: str, model: dict, *, allow_target_topology_changes: bool,
) -> None:
    exported_flag = _treatment_rows(parameters, export_text, "treat_holes_3d")[1]
    enabled = _flag(parameters["treat_holes_3d"], "treat_holes_3d")
    if enabled != _flag(exported_flag, "exported treat_holes_3d"):
        raise ValueError("Holes 3D activation differs between the Session readback and export")
    if not enabled:
        return

    exported = {
        key: _treatment_rows(parameters, export_text, key)[1]
        for key in ("rule_hole_3d", "treatment_hole_3d", "recognize_holes_3d", "create_perims_on_zones")
    }
    binding = session_params._rule_group_binding(parameters, "hole_3d")
    if binding != session_params._rule_group_binding(exported, "hole_3d"):
        raise ValueError("Holes 3D rules differ between the Session readback and export")
    rules, _unused = binding
    active = [(fields, treatment) for fields, _, treatment in rules if fields.get("active") == "true"]
    if any(treatment.get("zones") == "true" for _, treatment in active) and _flag(
        exported["create_perims_on_zones"], "create_perims_on_zones",
    ):
        raise ValueError("Holes 3D zones require create_perims_on_zones=false")

    ranges = [value for fields, _ in active if (value := session_params._hole_3d_straight_through_range(fields))]
    if not ranges:
        return
    if _flag(parameters["recognize_holes_3d"], "recognize_holes_3d") or _flag(
        exported["recognize_holes_3d"], "exported recognize_holes_3d",
    ):
        raise ValueError("Holes 3D diameter tiers require existing features and recognize_holes_3d=false")

    holes = sorted(key for key in model["target_keys"] if key[0] == "HOLE 3D")
    # Native Batch can split a periodic cylindrical wall during meshing.
    if holes and not allow_target_topology_changes:
        raise ValueError("Holes 3D diameter tiers require allow_target_topology_changes=true")
    for hole in holes:
        _, ident = hole
        fields = model["rows"][hole]["fields"]
        straight, blind = (str(fields.get(key, "")).casefold() for key in ("Straight", "Blind"))
        if {straight, blind} - _BOOLEAN_VALUES:
            raise ValueError(f"HOLE 3D {ident} has unreadable Straight or Blind fields")
        if straight not in _TRUE_VALUES or blind in _TRUE_VALUES:
            continue
        diameters = [fields.get(key) for key in ("Diameter 1", "Diameter 2")]
        if any(type(value) not in (float, int) or not math.isfinite(value) or value <= 0 for value in diameters):
            raise ValueError(f"HOLE 3D {ident} has unreadable opening diameters")
        smaller, larger = sorted(diameters)
        if math.isclose(smaller, larger, rel_tol=1e-6) or all(
            upper < smaller or larger < lower for lower, upper in ranges
        ):
            continue
        # Both ends must select the same first structured tier. ANSA applies
        # the native rule and controls the actual tube discretization.
        small_tier, large_tier = (
            next((bounds for bounds in ranges if bounds[0] <= diameter <= bounds[1]), None)
            for diameter in (smaller, larger)
        )
        if small_tier is None or small_tier != large_tier:
            raise ValueError(f"HOLE 3D {ident} requires both openings to match the same first diameter tier")


def _chamfer_candidates(part_ids: list[int], model: dict, option: str) -> list[dict]:
    candidates = []
    for part_id in part_ids:
        features = model["parts"]["features_by_part"][("ANSAPART", part_id)]
        for feature in features:
            if feature["entity"]["type"] != "CHAMFER":
                continue
            face_ids = sorted(member["id"] for member in feature["contents"] if member["type"] == "FACE")
            if not face_ids:
                raise ValueError(f"target CHAMFER {feature['entity']['id']} has no readable CAD FACE scope")
            candidates.append({"part_id": part_id, "feature_id": feature["entity"]["id"], "face_ids": face_ids})
    if not candidates:
        raise ValueError(f"allow_chamfer_{option} requires a recognized CHAMFER in the target Parts")
    return sorted(candidates, key=lambda item: (item["part_id"], item["feature_id"]))


def _native_equal(actual: Any, expected: Any) -> bool:
    return session_params._semantic(actual, expected) == expected


def _key(reference: dict) -> tuple[str, int]:
    return reference["type"], reference["id"]


def _references(base: Any, deck: int, values: Any, label: str) -> list[dict]:
    if type(values) is int and values == 0:
        return []
    if type(values) not in (list, tuple):
        raise RuntimeError(f"{label} did not return a complete entity list")
    result = [catalog._entity_reference(base, deck, value) for value in values]
    if len({_key(item) for item in result}) != len(result):
        raise RuntimeError(f"{label} returned duplicate entity identities")
    return result


def _workspace(state: Any) -> Path:
    root = meshing_context._session_directory(state)
    for _ in range(8):
        target = root / ("bm-" + uuid.uuid4().hex[:12])
        try:
            target.mkdir(mode=0o700)
        except FileExistsError:
            continue
        if meshing_context._component_has_reparse_point(target):
            raise ValueError("Batch Mesh run workspace is a reparse point")
        return target
    raise RuntimeError("could not allocate a private Batch Mesh run workspace")


def _cleanup_workspace(directory: Path) -> None:
    if not directory.exists():
        return
    if not directory.is_dir() or meshing_context._component_has_reparse_point(directory):
        raise ValueError("refusing to clean an invalid Batch Mesh run workspace")
    for child in directory.iterdir():
        if not child.is_file() or meshing_context._component_has_reparse_point(child):
            raise ValueError("Batch Mesh run workspace contains an unexpected non-file")
        child.unlink()
    directory.rmdir()


def _save_file(
    state: Any,
    directory: Path,
    owner: Any,
    method_name: str,
    suffix: str,
    prefix_args: tuple[Any, ...] = (),
) -> dict:
    method = getattr(owner, method_name, None)
    if not callable(method):
        raise NotImplementedError(f"ANSA native API {method_name} is unavailable")
    before = meshing_context._suffix_names(directory, suffix)
    target = directory / (uuid.uuid4().hex + suffix)
    if target.exists() or meshing_context._component_has_reparse_point(target):
        raise ValueError("native Batch snapshot path is not fresh")
    if len(str(target)) >= 260:
        raise ValueError("private runtime path is too long for native Batch exports")
    status = method(*prefix_args, str(target))
    if type(status) is not int or status != 1:
        raise RuntimeError(f"{method_name} returned {status!r}; expected int 1")
    after = meshing_context._suffix_names(directory, suffix)
    if after - before != {target.name}:
        raise RuntimeError(f"{method_name} did not create one unique {suffix} file")
    text, digest = meshing_context._read_text(target, directory, suffix)
    return {
        "path": target,
        "sha256": digest,
        "size": len(text.encode("utf-8")),
        "text": text,
    }


def _session_snapshot(
    state: Any,
    base: Any,
    deck: int,
    batchmesh: Any,
    session_id: int,
    workspace: Path,
) -> dict:
    session, reference = catalog._get_entity(
        base, deck, session_params.SESSION_TYPE, session_id
    )
    card = volume._read_full_card(
        base, deck, session, reference, "Batch Mesh Session"
    )
    members = session_params._member_part_ids(base, deck, session, batchmesh)
    parameters = session_params._read_native(
        batchmesh, session, session_params.PARAMETER_NAMES
    )
    active_api = getattr(batchmesh, "GetBatchMeshItemActiveState", None)
    if not callable(active_api):
        raise NotImplementedError(
            "ANSA batchmesh.GetBatchMeshItemActiveState is unavailable"
        )
    active = active_api(session)
    if type(active) is not bool:
        raise RuntimeError(
            "GetBatchMeshItemActiveState did not return a boolean"
        )
    mesh_params = _save_file(
        state,
        workspace,
        batchmesh,
        "SaveSessionMeshParams",
        ".ansa_mpar",
        (session,),
    )
    quality = _save_file(
        state,
        workspace,
        batchmesh,
        "SaveSessionQualityCriteria",
        ".ansa_qual",
        (session,),
    )
    return {
        "session": session,
        "reference": reference,
        "card": card,
        "member_part_ids": members,
        "active": active,
        "parameters": parameters,
        "mesh_params": mesh_params,
        "quality": quality,
    }


def _global_snapshot(base: Any, mesh: Any, workspace: Path, state: Any) -> dict:
    mesh_params = _save_file(
        state, workspace, mesh, "SaveMeshParams", ".ansa_mpar"
    )
    quality = _save_file(
        state, workspace, mesh, "SaveQualityCriteria", ".ansa_qual"
    )
    return {
        "mesh_params": mesh_params,
        "quality": quality,
        "settings": meshing._settings(base),
    }


def _part_scope(base: Any, deck: int) -> dict:
    parts = volume._collect(base, deck, "ANSAPART")
    if not parts:
        raise RuntimeError("ANSAPART inventory is empty or unreadable")
    constructor = getattr(base, "FeatureHandler", None)
    if not callable(constructor):
        raise NotImplementedError("ANSA FeatureHandler is unavailable")
    handler = constructor([part for part, _reference in parts])
    features_of_part = getattr(handler, "get_features_of_part", None)
    if not callable(features_of_part):
        raise NotImplementedError("FeatureHandler.get_features_of_part is unavailable")

    members_by_part: dict[tuple[str, int], set[tuple[str, int]]] = {}
    contents_by_part: dict[tuple[str, int], set[tuple[str, int]]] = {}
    features_by_part: dict[tuple[str, int], list[dict]] = {}
    feature_owners: dict[tuple[str, int], set[tuple[str, int]]] = {}
    signatures: dict[tuple[str, int], list[list[Any]]] = {}

    for part, part_ref in parts:
        part_key = _key(part_ref)
        members = volume._collect(
            base, deck, "__ALL_ENTITIES__", container=part
        )
        member_refs = [reference for _entity, reference in members]
        member_keys = {_key(reference) for reference in member_refs}
        features = features_of_part(part)
        if type(features) not in (list, tuple):
            raise RuntimeError(
                f"FeatureHandler.get_features_of_part(ANSAPART {part_ref['id']}) "
                "did not return a complete list"
            )
        feature_rows = []
        signature = [["part", part_ref["id"]]]
        for feature in features:
            feature_ref = catalog._entity_reference(base, deck, feature)
            feature_key = _key(feature_ref)
            feature_owners.setdefault(feature_key, set()).add(part_key)
            contents = volume._collect(
                base, deck, "__ALL_ENTITIES__", container=feature
            )
            content_refs = [reference for _entity, reference in contents]
            content_keys = {_key(reference) for reference in content_refs}
            feature_rows.append(
                {
                    "part_id": part_ref["id"],
                    "entity": feature_ref,
                    "contents": sorted(content_refs, key=lambda item: _key(item)),
                }
            )
            signature.append(
                [
                    "feature",
                    feature_ref["type"],
                    feature_ref["id"],
                    sorted(_key(item) for item in content_refs),
                ]
            )
        members_by_part[part_key] = member_keys
        contents_by_part[part_key] = member_keys.union(
            {_key(row["entity"]) for row in feature_rows},
            *[
                {_key(item) for item in row["contents"]}
                for row in feature_rows
            ],
        )
        features_by_part[part_key] = feature_rows
        signatures[part_key] = signature

    shared = sorted(
        key for key, owners in feature_owners.items() if len(owners) > 1
    )
    return {
        "parts": parts,
        "members_by_part": members_by_part,
        "contents_by_part": contents_by_part,
        "features_by_part": features_by_part,
        "feature_owners": feature_owners,
        "shared_features": shared,
        "signatures": signatures,
    }


def _face_shells(
    base: Any, mesh: Any, deck: int, face_ids: set[int]
) -> tuple[dict[int, int], dict[int, list[int]]]:
    getter = getattr(base, "GetFaceMacro", None)
    shells = getattr(mesh, "GetMacroShells", None)
    if not callable(getter) or not callable(shells):
        raise NotImplementedError("GetFaceMacro/GetMacroShells is unavailable")
    owners = {}
    for face_id in sorted(face_ids):
        face, _reference = catalog._get_entity(base, deck, "FACE", face_id)
        macro = getter(face)
        if macro is None:
            raise RuntimeError(f"FACE {face_id} has no readable native macro")
        references = _references(
            base,
            deck,
            shells([macro]),
            f"GetMacroShells(FACE {face_id})",
        )
        for reference in references:
            if reference["type"] not in _SHELL_TYPES:
                raise RuntimeError(
                    f"GetMacroShells(FACE {face_id}) returned {reference['type']}"
                )
            owners.setdefault(reference["id"], []).append(face_id)
    # Preserve the historical last-FACE-wins ownership while retaining the
    # complete owner set for the composite coverage audit.
    result = {
        shell_id: sorted(face_owner_ids)[-1]
        for shell_id, face_owner_ids in owners.items()
    }
    return result, {
        shell_id: sorted(face_owner_ids)
        for shell_id, face_owner_ids in owners.items()
    }


def _model_snapshot(base: Any, mesh: Any, deck: int, part_ids: list[int]) -> dict:
    scope = native._capture_scope(base, deck)
    rows = native._scope_map(scope)
    parts = _part_scope(base, deck)
    selected_keys = {("ANSAPART", part_id) for part_id in part_ids}
    target_keys = set(selected_keys)
    for selected_key in selected_keys:
        target_keys.update(parts["contents_by_part"][selected_key])
    outside_keys = set(rows) - target_keys - {
        (session_params.SESSION_TYPE, 0)
    }
    outside_keys = {
        key
        for key in outside_keys
        if key[0] != session_params.SESSION_TYPE
    }
    shared_members = []
    for key, contents in parts["contents_by_part"].items():
        if key in selected_keys:
            continue
        shared_members.extend(sorted(target_keys.intersection(contents)))
    faces = {key[1] for key in target_keys if key[0] == "FACE"}
    face_shells, face_shell_owners = _face_shells(
        base, mesh, deck, faces
    )
    elements = {
        _key(reference)
        for _entity, reference in volume._collect(base, deck, "__ELEMENTS__")
    }
    return {
        "scope": scope,
        "rows": rows,
        "parts": parts,
        "selected_part_keys": selected_keys,
        "target_keys": target_keys,
        "outside_keys": outside_keys,
        "shared_members": sorted(set(shared_members)),
        "face_shells": face_shells,
        "face_shell_owners": face_shell_owners,
        "element_keys": elements,
    }


def _validate_part_scope(part_ids: list[int], model: dict) -> dict:
    part_rows = []
    for part_id in part_ids:
        part_key = ("ANSAPART", part_id)
        row = model["rows"].get(part_key)
        if row is None:
            raise RuntimeError(f"ANSAPART {part_id} is missing from native scope")
        status = row["fields"].get("Features Status")
        if type(status) is not str or status.strip().casefold() != "recognized":
            raise ValueError(
                f"ANSAPART {part_id} must have Recognized CAD Features Status"
            )
        contents = model["parts"]["contents_by_part"][part_key]
        faces = sorted(key[1] for key in contents if key[0] == "FACE")
        if not faces:
            raise ValueError(f"ANSAPART {part_id} must contain at least one FACE")
        forbidden = sorted(
            key for key in contents if key[0] in {"VOLUME", "SOLID", "ELEMENT_SOLID"}
        )
        if forbidden:
            raise ValueError(
                f"ANSAPART {part_id} contains unsupported VOLUME/SOLID members"
            )
        target_elements = sorted(contents.intersection(model["element_keys"]))
        if target_elements:
            raise ValueError(
                f"ANSAPART {part_id} already contains FE elements"
            )
        feature_ids = sorted(
            row["entity"]["id"]
            for row in model["parts"]["features_by_part"][part_key]
        )
        part_rows.append(
            {
                "part_id": part_id,
                "face_ids": faces,
                "feature_ids": feature_ids,
                "features_status": status,
            }
        )
    if model["shared_members"] or model["parts"]["shared_features"]:
        raise ValueError(
            "selected Part entities or Features are shared with an outside Part"
        )
    if model["face_shells"]:
        raise ValueError("selected Part FACE macros already have FE SHELL members")
    return {"parts": part_rows, "part_count": len(part_rows), "existing_mesh": "absent"}


def _validate_preconditions(
    clean: dict,
    session: dict,
    model: dict,
) -> dict:
    if session["member_part_ids"] != clean["part_ids"]:
        raise ValueError(
            "part_ids must exactly match batchmesh.GetPartsFromSession"
        )
    scope = _validate_part_scope(clean["part_ids"], model)
    parameters = session["parameters"]
    required = {
        "bm_features_handling": "keep",
        "existing_mesh_treatment": "erase",
        "orientation_definition": "keep",
        "macro_perimeters": "keep",
    }
    for name, expected in required.items():
        actual = _single_native(parameters.get(name), name).casefold()
        if actual != expected:
            raise ValueError(f"{name} must be {expected!r} for Batch Mesh run")
    element_type = _single_native(parameters.get("element_type"), "element_type")
    if element_type.casefold() not in {
        value.casefold() for value in _SUPPORTED_ELEMENTS
    }:
        raise ValueError("element_type must be Tria, Quad or Mixed")
    export_text = session["mesh_params"]["text"]
    allow_sharpen = clean["allow_chamfer_sharpen"]
    allow_split = clean.get("allow_chamfer_split", False)
    defeaturing = _enabled_defeaturing(
        parameters, export_text, allow_chamfer_sharpen=allow_sharpen, allow_chamfer_split=allow_split,
    )
    if defeaturing is not None:
        raise ValueError(
            f"enabled {defeaturing} feature treatment uses defeaturing=true, "
            "which is outside this run contract"
        )
    _validate_hole_3d_run(parameters, export_text, model,
                          allow_target_topology_changes=clean["allow_target_topology_changes"])
    if _flag(parameters.get("treat_stamps"), "treat_stamps") and _single_native(
        parameters.get("stamps_apply_dm_representation"), "stamps_apply_dm_representation",
    ).casefold() != "off":
        raise ValueError("applying a Stamp DM representation is outside this run contract")
    candidates_by_option = {"chamfer_sharpen_candidates": [], "chamfer_split_candidates": []}
    if allow_sharpen or allow_split:
        active_modes = _verified_chamfer_modes(parameters, export_text)
        for option, allowed in (("sharpen", allow_sharpen), ("split", allow_split)):
            if allowed:
                if option not in active_modes:
                    raise ValueError(f"allow_chamfer_{option} requires an active native rule using {option}")
                candidates_by_option[f"chamfer_{option}_candidates"] = _chamfer_candidates(clean["part_ids"], model, option)
    enabled_treatments = [
        name for name in _FEATURE_FLAGS if _flag(parameters.get(name), name)
    ]
    return {
        **scope,
        "enabled_feature_treatments": enabled_treatments,
        **candidates_by_option,
        "allow_target_topology_changes": clean[
            "allow_target_topology_changes"
        ],
        "features_handling": "Keep",
        "mesh_treatment": "Erase",
    }


def _plan_binding(clean: dict, context: dict, session: dict, model: dict) -> dict:
    return {
        "request": clean,
        "context": context,
        "session_card": session["card"],
        "member_part_ids": session["member_part_ids"],
        "session_active": session["active"],
        "session_parameters": session["parameters"],
        "session_mesh_params_sha256": session["mesh_params"]["sha256"],
        "session_quality_sha256": session["quality"]["sha256"],
        "scope_sha256": native._hash(model["scope"]),
        "target_signature": sorted(
            (
                key,
                model["parts"]["signatures"][key],
            )
            for key in model["selected_part_keys"]
        ),
    }


def _capture_plan(
    state: Any,
    base: Any,
    mesh: Any,
    batchmesh: Any,
    clean: dict,
) -> dict:
    deck = catalog._deck(base, clean)
    context = volume._execution_context(state, deck)
    workspace = _workspace(state)
    try:
        session = _session_snapshot(
            state, base, deck, batchmesh, clean["session_id"], workspace
        )
        globals_ = _global_snapshot(base, mesh, workspace, state)
        model = _model_snapshot(base, mesh, deck, clean["part_ids"])
        preconditions = _validate_preconditions(clean, session, model)
        binding = _plan_binding(clean, context, session, model)
        return {
            "workspace": workspace,
            "deck": deck,
            "context": context,
            "session": session,
            "globals": globals_,
            "model": model,
            "preconditions": preconditions,
            "plan_sha256": native._hash(binding),
        }
    except Exception:
        try:
            _cleanup_workspace(workspace)
        except Exception:
            pass
        raise


def _public_plan(prepared: dict, clean: dict) -> dict:
    session, globals_ = prepared["session"], prepared["globals"]
    return {
        "ok": True,
        "mode": "plan",
        "read_only": True,
        "usable_for_mutation": False,
        "plan_sha256": prepared["plan_sha256"],
        "context": prepared["context"],
        "session_id": clean["session_id"],
        "part_ids": clean["part_ids"],
        "member_part_ids": session["member_part_ids"],
        "session_active": session["active"],
        "time_limit_minutes": clean["time_limit_minutes"],
        "allow_target_topology_changes": clean[
            "allow_target_topology_changes"
        ],
        "allow_chamfer_sharpen": clean["allow_chamfer_sharpen"],
        "allow_chamfer_split": clean.get("allow_chamfer_split", False),
        "session_card": session["card"],
        "preconditions": prepared["preconditions"],
        "scope": {
            "complete": True,
            "sha256": native._hash(prepared["model"]["scope"]),
            "entity_count": len(prepared["model"]["scope"]["entities"]),
            "target_entity_count": len(prepared["model"]["target_keys"]),
            "outside_entity_count": len(prepared["model"]["outside_keys"]),
        },
        "private_exports": {
            "session_mesh_params_sha256": session["mesh_params"]["sha256"],
            "session_quality_sha256": session["quality"]["sha256"],
            "global_mesh_params_sha256": globals_["mesh_params"]["sha256"],
            "global_quality_sha256": globals_["quality"]["sha256"],
        },
        "mesh_generated": False,
        "quality_status": "not_evaluated",
        "engineering_validation": "not_evaluated",
    }


def _mesh_values(snapshot: dict) -> dict:
    values = quality_options._parameter_values(snapshot["text"])
    if not values:
        raise RuntimeError("global Mesh Parameters export has no assignments")
    return values


def _quality_signature(snapshot: dict) -> dict:
    try:
        rows, assignments = meshing_context._parse_criteria(snapshot["text"])
        return meshing_context._criteria_semantics(rows, assignments)
    except ValueError:
        # A session/global export may legitimately contain metadata without
        # any enabled shell/solid criteria row. The exact private export still
        # provides a conservative comparison.
        return {"raw_sha256": snapshot["sha256"]}


def _restore_global(
    state: Any,
    base: Any,
    mesh: Any,
    workspace: Path,
    before: dict,
) -> dict:
    errors = []
    mesh_result = {"restore_attempted": True, "verified": False}
    quality_result = {
        "unchanged": False,
        "restore_attempted": False,
        "verified": False,
    }
    settings_result = {"verified": False}
    try:
        status = mesh.ReadMeshParams(str(before["mesh_params"]["path"]))
        if type(status) is not int or status != 1:
            raise RuntimeError(f"ReadMeshParams returned {status!r}")
        after = _save_file(
            state, workspace, mesh, "SaveMeshParams", ".ansa_mpar"
        )
        if _mesh_values(after) != _mesh_values(before["mesh_params"]):
            raise RuntimeError("global Mesh Parameters restore readback differs")
        mesh_result["verified"] = True
    except Exception as exc:
        errors.append("Mesh Parameters restore: " + native._error_text(exc))

    try:
        current = _save_file(
            state, workspace, mesh, "SaveQualityCriteria", ".ansa_qual"
        )
        quality_result["unchanged"] = (
            current["sha256"] == before["quality"]["sha256"]
        )
        if not quality_result["unchanged"]:
            quality_result["restore_attempted"] = True
            status = mesh.ReadQualityCriteria(str(before["quality"]["path"]))
            if type(status) is not int or status != 1:
                raise RuntimeError(f"ReadQualityCriteria returned {status!r}")
        verified = _save_file(
            state, workspace, mesh, "SaveQualityCriteria", ".ansa_qual"
        )
        if _quality_signature(verified) != _quality_signature(before["quality"]):
            raise RuntimeError("global quality criteria restore readback differs")
        quality_result["verified"] = True
    except Exception as exc:
        errors.append("quality criteria restore: " + native._error_text(exc))

    try:
        current_settings = meshing._settings(base)
        settings_result.update(
            before=before["settings"],
            after=current_settings,
            verified=current_settings == before["settings"],
        )
        if not settings_result["verified"]:
            raise RuntimeError("global mesh settings changed during run")
    except Exception as exc:
        errors.append("mesh settings restore: " + native._error_text(exc))

    return {
        "mesh_params": mesh_result,
        "quality": quality_result,
        "settings": settings_result,
        "errors": errors,
        "verified": not errors,
    }


def _element_nodes(row: dict, node_type: str, connectivity_prefix: str) -> set[int]:
    result = set()
    node_field = re.escape(connectivity_prefix) + r"[0-9]+"
    for name, value in row.get("fields", {}).items():
        if not re.fullmatch(node_field, str(name)):
            continue
        if isinstance(value, dict) and value.get("type") == node_type:
            value = value.get("id")
        if isinstance(value, str) and value.isdecimal():
            value = int(value)
        if type(value) is int and value > 0:
            result.add(value)
    return result


def _refs(keys: list[tuple[str, int]]) -> list[dict]:
    return [{"type": kind, "id": ident} for kind, ident in keys]


def _normalized_part(row: dict) -> dict:
    return {
        "entity": row.get("entity"),
        "card_fields": [
            name
            for name in row.get("card_fields", [])
            if name not in _PART_NORMALIZED_FIELDS
        ],
        "fields": {
            name: value
            for name, value in row.get("fields", {}).items()
            if name not in _PART_NORMALIZED_FIELDS
            and name != "Representation"
        },
    }


def _is_target_topology_type(kind: str) -> bool:
    return kind in _TARGET_TOPOLOGY_TYPES


def _same_stamp_except_derived_fields(before: dict, after: dict) -> bool:
    # Batch can recompute the Stamp classification and size from its perimeters.
    # Keep its identity, height, DM links, name and every other card field bound.
    derived = {"Size", "Top"}
    return catalog._strict_equal(
        {**before, "fields": {name: value for name, value in before["fields"].items() if name not in derived}},
        {**after, "fields": {name: value for name, value in after["fields"].items() if name not in derived}},
    )


def _scope_audit(
    before: dict,
    after: dict,
    *,
    node_type: str,
    connectivity_prefix: str = "G",
    allow_target_topology_changes: bool = False,
) -> dict:
    errors = []
    before_keys = set(before["rows"])
    after_keys = set(after["rows"])
    selected = before["selected_part_keys"]
    after_members = after["parts"]["contents_by_part"]
    target_after = set(selected)
    for key in selected:
        target_after.update(after_members.get(key, set()))
    target_added = sorted(target_after - before["target_keys"])
    target_deleted = []
    target_changed = []
    part_field_changes = []

    changed_outside = []
    for key in sorted(before["outside_keys"]):
        old = before["rows"].get(key)
        new = after["rows"].get(key)
        if old is None or new is None or not catalog._strict_equal(old, new):
            changed_outside.append(key)
    if changed_outside:
        errors.append(
            "card, coordinate or engineering definition changed outside target: "
            + ", ".join(f"{kind} {ident}" for kind, ident in changed_outside[:20])
        )
    before_members = before["parts"]["contents_by_part"]
    changed_outside_membership = sorted(
        key for key in (before_members.keys() | after_members.keys()) - selected
        if before_members.get(key) != after_members.get(key)
    )
    if changed_outside_membership:
        errors.append(
            "entity membership changed outside target: "
            + ", ".join(f"{kind} {ident}" for kind, ident in changed_outside_membership[:20])
        )
    shared_members = after["shared_members"]
    if shared_members:
        errors.append(
            "target entities are now shared with an outside Part: "
            + ", ".join(f"{kind} {ident}" for kind, ident in shared_members[:20])
        )

    for key in sorted(selected):
        old = before["rows"].get(key)
        new = after["rows"].get(key)
        if old is None or new is None:
            errors.append(f"selected {key[0]} {key[1]} identity changed")
            continue
        if not catalog._strict_equal(
            _normalized_part(old), _normalized_part(new)
        ):
            errors.append(
                f"selected ANSAPART {key[1]} Name or engineering definition changed"
            )
        old_representation = old.get("fields", {}).get("Representation")
        new_representation = new.get("fields", {}).get("Representation")
        if old_representation != new_representation:
            # Native Batch can assign Untitled when it generates the mesh representation.
            allowed = (
                allow_target_topology_changes
                and old_representation in ("", "translated_cad")
                and new_representation == "Untitled"
            )
            if allowed:
                part_field_changes.append(
                    {
                        "entity": {"type": "ANSAPART", "id": key[1]},
                        "field": "Representation",
                        "before": old_representation,
                        "after": new_representation,
                    }
                )
            else:
                errors.append(
                    f"selected ANSAPART {key[1]} Representation changed "
                    f"from {old_representation!r} to {new_representation!r}"
                )

    for key in sorted(before["target_keys"]):
        if key[0] == "ANSAPART":
            continue
        old = before["rows"].get(key)
        new = after["rows"].get(key)
        strict_target = (
            key[0] == node_type
            or key in before["element_keys"]
            or not _is_target_topology_type(key[0])
        )
        if old is None or new is None:
            target_deleted.append(key)
            if not allow_target_topology_changes or strict_target:
                errors.append(
                    f"original target {key[0]} {key[1]} was deleted"
                )
        elif not catalog._strict_equal(old, new):
            target_changed.append(key)
            derived_stamp_change = key[0] == "STAMP" and _same_stamp_except_derived_fields(old, new)
            if not allow_target_topology_changes or (strict_target and not derived_stamp_change):
                errors.append(
                    f"target {key[0]} {key[1]} changed"
                )
    if (target_deleted or target_changed) and not allow_target_topology_changes:
        errors.append(
            "target CAD, Feature or existing support entity changed while "
            "allow_target_topology_changes=false"
        )

    owners_after = after["parts"]["feature_owners"]
    outside_features = sorted(
        key for key in before["target_keys"] & owners_after.keys()
        if owners_after[key] - selected
    )
    for kind, ident in outside_features:
        errors.append(f"target Feature {kind} {ident} now belongs to an outside Part")

    new_keys = after_keys - before_keys
    new_elements = sorted(after["element_keys"] - before["element_keys"])
    macro_faces = after["face_shells"]
    owned_elements = {}
    unowned_elements = []
    for key in new_elements:
        row = after["rows"].get(key)
        owners = set()
        for part_key in selected:
            if key in after_members.get(part_key, set()):
                owners.add(part_key[1])
        part_id = row.get("part_id") if row is not None else None
        if part_id in {part_key[1] for part_key in selected}:
            owners.add(part_id)
        if key[0] in _SHELL_TYPES and key[1] in macro_faces:
            face_id = macro_faces[key[1]]
            for part_key in selected:
                if ("FACE", face_id) in after_members.get(part_key, set()):
                    owners.add(part_key[1])
        if len(owners) == 1:
            owned_elements[key] = next(iter(owners))
        else:
            unowned_elements.append(key)
    if unowned_elements:
        errors.append(
            "new FE ownership is unreadable or ambiguous: "
            + ", ".join(f"{kind} {ident}" for kind, ident in unowned_elements[:20])
        )

    needed_nodes = set()
    for key in owned_elements:
        row = after["rows"].get(key)
        if row is not None:
            needed_nodes.update((node_type, ident) for ident in _element_nodes(
                row, node_type, connectivity_prefix,
            ))
    owned_support = (set(owned_elements) | needed_nodes) & new_keys
    unowned_new = sorted(new_keys - target_after - owned_support)
    if unowned_new:
        errors.append(
            "unexpected new entity outside proven Part/FACE ownership: "
            + ", ".join(f"{kind} {ident}" for kind, ident in unowned_new[:20])
        )
    unexplained_target_additions = sorted(
        key
        for key in target_added
        if not _is_target_topology_type(key[0])
        and key[0] != node_type
        and key not in after["element_keys"]
    )
    if unexplained_target_additions:
        errors.append(
            "new target entities are outside supported CAD/topology/FE outputs: "
            + ", ".join(
                f"{kind} {ident}" for kind, ident in unexplained_target_additions[:20]
            )
        )

    target_changes = {
        "mode": (
            "explicitly_allowed"
            if allow_target_topology_changes
            else "strict"
        ),
        "added": _refs(target_added),
        "deleted": _refs(sorted(target_deleted)),
        "changed": _refs(sorted(target_changed)),
        "part_field_changes": part_field_changes,
        "counts": {
            "added": len(target_added),
            "deleted": len(target_deleted),
            "changed": len(target_changed),
            "part_fields": len(part_field_changes),
        },
    }

    return {
        "errors": errors,
        "outside_unchanged": not (changed_outside or changed_outside_membership or shared_members or outside_features),
        "target_geometry_unchanged": not (target_deleted or target_changed),
        "target_topology_changed": bool(
            target_added
            or target_deleted
            or target_changed
            or part_field_changes
        ),
        "target_topology_changes": target_changes,
        "new_element_keys": new_elements,
        "owned_element_keys": sorted(owned_elements),
        "unowned_element_keys": sorted(unowned_elements),
        "new_node_keys": sorted(needed_nodes & new_keys),
        "unexpected_new_keys": unowned_new,
    }


def _session_readback(
    state: Any,
    base: Any,
    deck: int,
    batchmesh: Any,
    prepared: dict,
    workspace: Path,
) -> dict:
    after = _session_snapshot(
        state,
        base,
        deck,
        batchmesh,
        prepared["session"]["reference"]["id"],
        workspace,
    )
    errors = []
    if after["reference"] != prepared["session"]["reference"]:
        errors.append("Batch Mesh Session identity changed")
    card_unchanged = catalog._strict_equal(
        after["card"], prepared["session"]["card"]
    )
    if not card_unchanged:
        errors.append("Batch Mesh Session card changed")
    if after["member_part_ids"] != prepared["session"]["member_part_ids"]:
        errors.append("Batch Mesh Session member Part IDs changed")
    for name, expected in prepared["session"]["parameters"].items():
        if not _native_equal(after["parameters"].get(name), expected):
            errors.append(f"unrequested Session parameter changed: {name}")
    if after["mesh_params"]["sha256"] != prepared["session"]["mesh_params"]["sha256"]:
        errors.append("full Session mesh parameter export changed")
    if after["quality"]["sha256"] != prepared["session"]["quality"]["sha256"]:
        errors.append("full Session quality criteria export changed")
    return {
        "parameters": after["parameters"],
        "card": after["card"],
        "member_part_ids": after["member_part_ids"],
        "identity_unchanged": (
            after["reference"] == prepared["session"]["reference"]
        ),
        "card_unchanged": card_unchanged,
        "full_configuration_unchanged": not errors,
        "errors": errors,
    }


def _element_type_counts(keys: list[tuple[str, int]], rows: dict) -> dict:
    counts = {}
    for key in keys:
        row = rows.get(key, {})
        native_type = row.get("fields", {}).get("type")
        name = native_type if type(native_type) is str and native_type else key[0]
        counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def _face_coverage(before: dict, after: dict, audit: dict) -> dict:
    owned = set(audit["owned_element_keys"])
    face_shell_owners = after.get(
        "face_shell_owners",
        {shell_id: [face_id] for shell_id, face_id in after["face_shells"].items()},
    )
    owned_by_face = {}
    unmapped = []
    for key in sorted(owned):
        face_ids = face_shell_owners.get(key[1], [])
        if key[0] not in _SHELL_TYPES or len(face_ids) != 1:
            unmapped.append(key)
            continue
        owned_by_face.setdefault(face_ids[0], []).append(key)
    rows = []
    covered = 0
    for part_key in sorted(before["selected_part_keys"]):
        part_id = part_key[1]
        face_ids = sorted(
            key[1]
            for key in after["parts"]["contents_by_part"].get(part_key, set())
            if key[0] == "FACE"
        )
        for face_id in face_ids:
            keys = owned_by_face.get(face_id, [])
            row = {
                "part_id": part_id,
                "face_id": face_id,
                "new_element_count": len(keys),
                "element_type_counts": _element_type_counts(keys, after["rows"]),
                "covered": bool(keys),
            }
            rows.append(row)
            covered += int(row["covered"])
    return {
        "complete": bool(rows) and covered == len(rows) and not unmapped,
        "face_count": len(rows),
        "covered_face_count": covered,
        "unmapped_element_count": len(unmapped),
        "unmapped_element_ids": [ident for _kind, ident in unmapped[:200]],
        "faces": rows,
    }


def _apply_prepared(
    state: Any,
    base: Any,
    mesh: Any,
    batchmesh: Any,
    constants: Any,
    prepared: dict,
    clean: dict,
    params: dict,
    *,
    prepared_verified: bool = False,
    backup_receipt: dict | None = None,
    timings: dict | None = None,
) -> dict:
    """Run one prepared Session, optionally using a shared verified backup."""
    started = time.monotonic()
    workspace = prepared["workspace"]
    result = {
        "ok": False,
        "mode": "apply",
        "status": "failed",
        "partial": False,
        "failed_stage": None,
        "read_only": False,
        "deck": prepared["deck"],
        "session_id": clean["session_id"],
        "part_ids": clean["part_ids"],
        "time_limit_minutes": clean["time_limit_minutes"],
        "allow_target_topology_changes": clean[
            "allow_target_topology_changes"
        ],
        "allow_chamfer_sharpen": clean["allow_chamfer_sharpen"],
        "chamfer_sharpen_candidates": prepared["preconditions"]["chamfer_sharpen_candidates"],
        "allow_chamfer_split": clean.get("allow_chamfer_split", False),
        "chamfer_split_candidates": prepared["preconditions"]["chamfer_split_candidates"],
        "plan_sha256": prepared["plan_sha256"],
        "api_called": False,
        "possible_effects": False,
        "recovery_required": False,
        "retry_safe": False,
        "native_return": None,
        "forcing_mesh_ids": [],
        "mesh_generated": False,
        "new_element_count": 0,
        "new_node_count": 0,
        "coverage_complete": False,
        "face_coverage": {
            "complete": False,
            "face_count": 0,
            "covered_face_count": 0,
            "unmapped_element_count": 0,
            "unmapped_element_ids": [],
            "faces": [],
        },
        "target_geometry_verified": False,
        "geometry_status": "not_evaluated",
        "scope_verified": False,
        "configuration_verified": False,
        "quality_status": "not_evaluated",
        "engineering_validation": "not_evaluated",
        "errors": [],
    }
    if timings is not None:
        result["timings_ms"] = timings
    backup_path = params.get("backup_path")
    obsolete_workspaces = []
    try:
        volume._same_context(state, clean["deck"], prepared["context"])
        if prepared_verified:
            if backup_receipt is None:
                raise ValueError("shared verified backup evidence is incomplete")
            result["backup"] = backup_receipt
        else:
            backup_started = time.monotonic()
            try:
                mark(state, "backup")
                backup_path, current_path, fingerprint = native._backup_preflight(base, params)
                volume._same_context(state, clean["deck"], prepared["context"])
                result["backup"] = native._verify_backup(
                    base, constants, backup_path, current_path, fingerprint
                )
                volume._same_context(state, clean["deck"], prepared["context"])
                after_backup = _capture_plan(state, base, mesh, batchmesh, clean)
                if after_backup["plan_sha256"] != prepared["plan_sha256"]:
                    _cleanup_workspace(after_backup["workspace"])
                    raise RuntimeError(
                        "Batch Mesh run plan changed after backup; native call not made"
                    )
                obsolete_workspaces.append(workspace)
                prepared = after_backup
                workspace = after_backup["workspace"]
            finally:
                if timings is not None:
                    timings["backup"] = round(
                        (time.monotonic() - backup_started) * 1000.0, 3
                    )
        if prepared["session"]["active"] is not True:
            raise ValueError(
                "Batch Mesh Session became inactive; RunSession was not called"
            )
        result["api_called"] = True
        result["possible_effects"] = True
        native_started = time.monotonic()
        try:
            mark(state, "batch_run")
            native_result = batchmesh.RunSession(
                prepared["session"]["session"],
                time_limit=clean["time_limit_minutes"],
                ret_ents=True,
            )
            if type(native_result) is not dict:
                raise RuntimeError(
                    "batchmesh.RunSession(ret_ents=True) did not return an object"
                )
            if set(native_result) != {"return", "forcing_mesh_ids"}:
                raise RuntimeError(
                    "batchmesh.RunSession returned an unexpected result shape"
                )
            result["native_return"] = native_result["return"]
            forcing = native_result["forcing_mesh_ids"]
            if type(forcing) is not list or any(
                type(item) is not int or item <= 0 for item in forcing
            ):
                raise RuntimeError(
                    "batchmesh.RunSession forcing_mesh_ids is not an ID list"
                )
            result["forcing_mesh_ids"] = forcing
        except Exception as exc:
            result["run_error"] = native._error_text(exc)
            result["errors"].append("RunSession call: " + result["run_error"])
        finally:
            if timings is not None:
                timings["native_run_session"] = round(
                    (time.monotonic() - native_started) * 1000.0, 3
                )

        mark(state, "readback")
        readback_started = time.monotonic()
        try:
            volume._same_context(state, clean["deck"], prepared["context"])
            result["context_verified"] = True
        except Exception as exc:
            result["context_verified"] = False
            result["context_readback_error"] = native._error_text(exc)
            result["errors"].append(
                "post-run context: " + result["context_readback_error"]
            )

        try:
            after = _model_snapshot(base, mesh, clean["deck"], clean["part_ids"])
            cards = mesh_cards(clean["deck"], constants)
            node_type = cards.node_type
            audit = _scope_audit(
                prepared["model"],
                after,
                node_type=node_type,
                connectivity_prefix=cards.connectivity_prefix,
                allow_target_topology_changes=clean[
                    "allow_target_topology_changes"
                ],
            )
            coverage = _face_coverage(prepared["model"], after, audit)
            result["errors"].extend(audit["errors"])
            new_node_ids = [ident for _kind, ident in audit["new_node_keys"]][:2000]
            result.update(
                {
                    "scope_verified": not audit["errors"],
                    "new_element_ids": [
                        ident for _kind, ident in audit["owned_element_keys"]
                    ][:2000],
                    "new_element_count": len(audit["owned_element_keys"]),
                    "node_type": node_type,
                    "new_node_ids": new_node_ids,
                    "new_node_count": len(audit["new_node_keys"]),
                    "new_grid_ids": new_node_ids if node_type == "GRID" else [],
                    "element_type_counts": _element_type_counts(
                        audit["owned_element_keys"], after["rows"]
                    ),
                    "unexpected_new_entity_count": len(
                        audit["unexpected_new_keys"]
                    ),
                    "outside_scope_verified": audit["outside_unchanged"],
                    "target_geometry_verified": audit[
                        "target_geometry_unchanged"
                    ] and not clean["allow_target_topology_changes"],
                    "geometry_status": (
                        "not_verified"
                        if clean["allow_target_topology_changes"]
                        or not audit["target_geometry_unchanged"]
                        else "verified"
                    ),
                    "target_topology_changed": audit[
                        "target_topology_changed"
                    ],
                    "target_topology_changes": audit[
                        "target_topology_changes"
                    ],
                    "mesh_generated": bool(audit["owned_element_keys"]),
                    "face_coverage": coverage,
                    "coverage_complete": coverage["complete"],
                }
            )
        except Exception as exc:
            result["model_readback_error"] = native._error_text(exc)
            result["errors"].append(
                "post-run model readback: " + result["model_readback_error"]
            )

        try:
            readback = _session_readback(
                state, base, clean["deck"], batchmesh, prepared, workspace
            )
            result["session_readback"] = readback
            result["errors"].extend(readback["errors"])
        except Exception as exc:
            result["session_readback_error"] = native._error_text(exc)
            result["errors"].append(
                "post-run Session readback: " + result["session_readback_error"]
            )
        if timings is not None:
            timings["readback"] = round(
                (time.monotonic() - readback_started) * 1000.0, 3
            )
    except Exception as exc:
        result["failed_stage"] = "pre_run"
        result["errors"].append(native._error_text(exc))
    finally:
        restore_started = time.monotonic()
        try:
            result["configuration_restore"] = _restore_global(
                state,
                base,
                mesh,
                workspace,
                prepared["globals"],
            )
        except Exception as exc:
            result["configuration_restore"] = {
                "verified": False,
                "errors": [native._error_text(exc)],
            }
        if timings is not None:
            timings["restore"] = round(
                (time.monotonic() - restore_started) * 1000.0, 3
            )
        try:
            _cleanup_workspace(workspace)
            result["artifacts_cleaned"] = True
        except Exception as exc:
            result["artifacts_cleaned"] = False
            result["artifact_cleanup_error"] = native._error_text(exc)
        for obsolete in obsolete_workspaces:
            try:
                _cleanup_workspace(obsolete)
            except Exception as exc:
                result["artifacts_cleaned"] = False
                result.setdefault("obsolete_artifact_cleanup_errors", []).append(
                    native._error_text(exc)
                )

    restore_ok = bool(result.get("configuration_restore", {}).get("verified"))
    configuration_ok = bool(
        result.get("session_readback", {}).get("full_configuration_unchanged")
    )
    result["configuration_verified"] = restore_ok and configuration_ok
    return_code = result["native_return"]
    success_return = type(return_code) is int and return_code == 1
    protection_ok = result["scope_verified"] and configuration_ok and restore_ok
    clean_success = (
        success_return
        and result["mesh_generated"]
        and protection_ok
        and result.get("context_verified") is True
        and "run_error" not in result
        and not result["errors"]
    )

    if clean_success:
        result["ok"] = True
        result["status"] = "succeeded"
    elif result["mesh_generated"]:
        result["status"] = "partial"
        result["partial"] = True
    if type(return_code) is not int:
        result["errors"].append(
            "batchmesh.RunSession did not return an integer status"
        )
    elif return_code in {0, 2, -1}:
        meanings = {
            0: "Session is not active",
            2: "Session did not run",
            -1: "Run was halted or aborted",
        }
        result["errors"].insert(0, meanings[return_code])
    elif return_code != 1:
        result["errors"].append(
            f"RunSession returned unsupported status {return_code!r}"
        )
    if not result["mesh_generated"]:
        result["errors"].append("run did not create proven target FE")
    if not protection_ok:
        result["errors"].append("run scope or configuration protection failed")

    result["possible_effects"] = result["api_called"] or bool(
        result["mesh_generated"]
    )
    result["recovery_required"] = bool(
        result["partial"]
        or not result["ok"]
        or not protection_ok
        or not restore_ok
    )
    result["error"] = "; ".join(dict.fromkeys(result["errors"]))[:4096] or None
    if timings is not None:
        timings["total"] = round((time.monotonic() - started) * 1000.0, 3)
    return result


def execute(state: Any, tool: str, params: dict) -> dict:
    """执行 Batch Mesh run 的只读计划或受控单 Session 应用。"""
    state.assert_main()
    if tool not in {"batchmesh_run_plan", "batchmesh_run_apply"}:
        raise ValueError("unsupported Batch Mesh run operation")
    applying = tool == "batchmesh_run_apply"
    required = ("deck", "session_id", "part_ids", "time_limit_minutes")
    optional = ("allow_target_topology_changes", "allow_chamfer_sharpen", "allow_chamfer_split")
    if applying:
        optional = (*optional, "expected_plan_sha256", "backup_path")
    params = _params(params, required, optional)
    time_limit = params["time_limit_minutes"]
    if type(time_limit) is not int or not 1 <= time_limit <= 60:
        raise ValueError("time_limit_minutes must be an integer from 1 to 60")
    allow_target_topology_changes = params.get(
        "allow_target_topology_changes", False
    )
    if type(allow_target_topology_changes) is not bool:
        raise ValueError("allow_target_topology_changes must be a boolean")
    allow_chamfer_sharpen = params.get("allow_chamfer_sharpen", False)
    allow_chamfer_split = params.get("allow_chamfer_split", False)
    for option, allowed in (("allow_chamfer_sharpen", allow_chamfer_sharpen), ("allow_chamfer_split", allow_chamfer_split)):
        if type(allowed) is not bool:
            raise ValueError(f"{option} must be a boolean")
        if allowed and not allow_target_topology_changes:
            raise ValueError(f"{option} requires allow_target_topology_changes=true")
    clean = {
        "deck": params["deck"],
        "session_id": catalog._positive_int(params["session_id"], "session_id"),
        "part_ids": sorted(native._id_list(params["part_ids"], "part_ids", _MAX_PARTS)),
        "time_limit_minutes": time_limit,
        "allow_target_topology_changes": allow_target_topology_changes,
        "allow_chamfer_sharpen": allow_chamfer_sharpen,
    }
    if allow_chamfer_split:
        clean["allow_chamfer_split"] = True
    if applying:
        native._validate_digest(
            params["expected_plan_sha256"], "expected_plan_sha256"
        )
        if type(params["backup_path"]) is not str or not params["backup_path"]:
            raise ValueError("backup_path is required for apply")

    from ansa import base, batchmesh, constants, mesh

    prepared = _capture_plan(state, base, mesh, batchmesh, clean)
    if not applying:
        try:
            return _public_plan(prepared, clean)
        finally:
            _cleanup_workspace(prepared["workspace"])

    if prepared["plan_sha256"] != params["expected_plan_sha256"]:
        _cleanup_workspace(prepared["workspace"])
        raise ValueError("Batch Mesh run plan is stale or the model changed")
    if prepared["session"]["active"] is not True:
        _cleanup_workspace(prepared["workspace"])
        raise ValueError("Batch Mesh Session is inactive; RunSession was not called")
    return _apply_prepared(
        state,
        base,
        mesh,
        batchmesh,
        constants,
        prepared,
        clean,
        params,
        timings={},
    )


__all__ = ["execute"]
