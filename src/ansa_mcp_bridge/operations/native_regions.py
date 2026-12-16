"""Read and detect closed shell-defined native ANSA volume regions."""

from collections import Counter, defaultdict
import hashlib
import json
import math

from ..deck_adapter import mesh_cards
from . import inspection, mesh_checks


def _entity_id(entity, label):
    value = getattr(entity, "_id", None)
    if type(value) is not int or value <= 0:
        raise RuntimeError(f"{label} has an invalid ANSA entity ID")
    return value


def _collect(base, deck, owner, entity_type):
    values = base.CollectEntities(deck, owner, entity_type)
    if type(values) not in (list, tuple):
        raise RuntimeError(f"CollectEntities did not return a complete {entity_type} list")
    entities = {}
    for entity in values:
        entity_id = _entity_id(entity, entity_type)
        if entity_id in entities:
            raise RuntimeError(f"CollectEntities returned duplicate {entity_type} {entity_id}")
        entities[entity_id] = entity
    return entities


def _normalize(params):
    inspection._params(params, ("face_blocks",))
    blocks = params["face_blocks"]
    if type(blocks) is not list or not blocks:
        raise ValueError("face_blocks must be a non-empty list")
    result = []
    for block_index, values in enumerate(blocks, 1):
        if type(values) is not list or not values:
            raise ValueError(f"face_blocks[{block_index - 1}] must be a non-empty list")
        if any(type(face_id) is not int or face_id <= 0 for face_id in values):
            raise ValueError(f"face_blocks[{block_index - 1}] must contain positive integer FACE IDs")
        if len(values) != len(set(values)):
            raise ValueError(f"face_blocks[{block_index - 1}] contains a duplicate FACE ID")
        result.append(sorted(values))
    if len({tuple(block) for block in result}) != len(result):
        raise ValueError("face_blocks must not contain duplicate blocks")
    return result


def _position(node, node_id):
    value = getattr(node, "position", None)
    if callable(value):
        value = value()
    try:
        point = list(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"node {node_id} has no readable position") from exc
    if len(point) != 3:
        raise RuntimeError(f"node {node_id} position must have three coordinates")
    result = []
    for coordinate in point:
        if isinstance(coordinate, bool) or not isinstance(coordinate, (int, float)):
            raise RuntimeError(f"node {node_id} position contains a non-numeric coordinate")
        coordinate = float(coordinate)
        if not math.isfinite(coordinate):
            raise RuntimeError(f"node {node_id} position contains a non-finite coordinate")
        result.append(coordinate)
    return result


def _surface_stats(shell_ids, connectivity):
    edge_uses = defaultdict(list)
    node_ids = set()
    for shell_id in shell_ids:
        nodes = connectivity[shell_id]
        node_ids.update(nodes)
        for index, left in enumerate(nodes):
            right = nodes[(index + 1) % len(nodes)]
            edge_uses[tuple(sorted((left, right)))].append(shell_id)

    adjacency = {shell_id: set() for shell_id in shell_ids}
    for users in edge_uses.values():
        for shell_id in users:
            adjacency[shell_id].update(users)
    components = 0
    unseen = set(shell_ids)
    while unseen:
        components += 1
        pending = [unseen.pop()]
        while pending:
            for neighbor in adjacency[pending.pop()] & unseen:
                unseen.remove(neighbor)
                pending.append(neighbor)

    boundary_edges = sum(len(users) == 1 for users in edge_uses.values())
    non_manifold_edges = sum(len(users) > 2 for users in edge_uses.values())
    return {
        "shell_count": len(shell_ids),
        "node_ids": sorted(node_ids),
        "closed": bool(shell_ids) and all(len(users) == 2 for users in edge_uses.values()),
        "connected": bool(shell_ids) and components == 1,
        "component_count": components,
        "boundary_edge_count": boundary_edges,
        "non_manifold_edge_count": non_manifold_edges,
    }


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _volume_readback(base, mesh, deck, volumes, cards, face_shells, block_shells, blocks):
    if not volumes:
        return {"status": "absent", "volume_ids": [], "matches": [], "unmatched_volume_ids": []}
    get_boundary = inspection._require_api(mesh, "GetVolumeBoundary", "ansa.mesh.GetVolumeBoundary")
    shell_kind = cards.shell_type
    rows = []
    for volume_id, volume in sorted(volumes.items()):
        boundary = get_boundary(volume)
        if type(boundary) not in (list, tuple):
            raise RuntimeError(f"VOLUME {volume_id} boundary is unavailable or incomplete")
        face_ids, shell_ids = [], []
        seen = set()
        for entity in boundary:
            reference = inspection._entity_reference(base, deck, entity)
            key = (reference["type"], reference["id"])
            if key in seen:
                raise RuntimeError(f"VOLUME {volume_id} boundary repeats {key[0]} {key[1]}")
            seen.add(key)
            if reference["type"] == "FACE":
                face_ids.append(reference["id"])
            elif reference["type"] == shell_kind:
                shell_ids.append(reference["id"])
            else:
                raise RuntimeError(
                    f"VOLUME {volume_id} boundary returned unsupported {reference['type']!r}"
                )
        face_ids.sort()
        shell_ids.sort()
        boundary_shells = set(shell_ids)
        for face_id in face_ids:
            if face_id not in face_shells:
                raise RuntimeError(f"VOLUME {volume_id} boundary FACE {face_id} is outside the model")
            boundary_shells.update(face_shells[face_id])
        candidates = []
        for index, block in enumerate(blocks, 1):
            expected_shells = set(block_shells[index - 1])
            if boundary_shells != expected_shells:
                continue
            expected_faces = set(block)
            if face_ids and set(face_ids) != expected_faces:
                continue
            candidates.append(index)
        rows.append({
            "volume_id": volume_id,
            "face_ids": face_ids,
            "shell_ids": shell_ids,
            "block_indices": candidates,
        })

    matched = [row for row in rows if len(row["block_indices"]) == 1]
    matched_blocks = [row["block_indices"][0] for row in matched]
    complete = len(rows) == len(blocks) and len(matched) == len(rows) and len(set(matched_blocks)) == len(blocks)
    matches = [
        {"volume_id": row["volume_id"], "block_index": row["block_indices"][0]}
        for row in matched
    ]
    return {
        "status": "matched" if complete else "mismatch",
        "volume_ids": sorted(volumes),
        "matches": sorted(matches, key=lambda row: row["block_index"]),
        "unmatched_volume_ids": sorted(row["volume_id"] for row in rows if len(row["block_indices"]) != 1),
    }


def _capture(base, mesh, deck, blocks):
    cards = mesh_cards(deck)
    faces = _collect(base, deck, None, "FACE")
    shells = _collect(base, deck, None, cards.shell_type)
    solids = _collect(base, deck, None, cards.solid_type)
    volumes = _collect(base, deck, None, "VOLUME")

    errors = []
    face_ids = sorted(faces)
    shell_ids = sorted(shells)
    if not face_ids:
        errors.append("the model has no FACE entities")
    if not shell_ids:
        errors.append("the model has no surface shell elements")
    if solids:
        errors.append(f"the model contains {len(solids)} solid elements")

    get_macro_shells = inspection._require_api(mesh, "GetMacroShells", "ansa.mesh.GetMacroShells")
    face_shells = {}
    shell_owners = defaultdict(list)
    for face_id, face in sorted(faces.items()):
        values = get_macro_shells([face])
        if type(values) is int and values == 0:  # ANSA unmeshed Macro sentinel
            values = []
        if type(values) not in (list, tuple):
            raise RuntimeError(f"GetMacroShells(FACE {face_id}) did not return a complete entity list")
        ids = sorted(_entity_id(entity, f"FACE {face_id} macro SHELL") for entity in values)
        if len(ids) != len(set(ids)):
            raise RuntimeError(f"FACE {face_id} macro contains duplicate SHELL entities")
        face_shells[face_id] = ids
        if not ids:
            errors.append(f"FACE {face_id} has no surface mesh")
        for shell_id in ids:
            if shell_id not in shells:
                errors.append(f"FACE {face_id} references SHELL {shell_id} outside the model inventory")
            shell_owners[shell_id].append(face_id)

    for shell_id in shell_ids:
        owners = shell_owners.get(shell_id, [])
        if len(owners) != 1:
            errors.append(f"SHELL {shell_id} must belong to exactly one model FACE")

    connectivity = {
        shell_id: mesh_checks._shell_connectivity(base, deck, shells[shell_id], cards)
        for shell_id in shell_ids
    }
    connected_nodes = {node_id for node_ids in connectivity.values() for node_id in node_ids}
    nodes = _collect(base, deck, None, cards.node_type)
    if set(nodes) != connected_nodes:
        errors.append("the model node inventory does not exactly match the surface shell connectivity")
    node_positions = {node_id: _position(nodes[node_id], node_id) for node_id in sorted(connected_nodes & set(nodes))}

    block_face_usage = defaultdict(list)
    block_shells = []
    for block_index, block in enumerate(blocks, 1):
        for face_id in block:
            block_face_usage[face_id].append(block_index)
        block_shells.append(sorted({shell_id for face_id in block for shell_id in face_shells.get(face_id, [])}))

    model_face_set = set(face_ids)
    requested_face_set = {face_id for block in blocks for face_id in block}
    missing_faces = sorted(model_face_set - requested_face_set)
    extra_faces = sorted(requested_face_set - model_face_set)
    if missing_faces:
        errors.append(f"face_blocks omit model FACE IDs {missing_faces}")
    if extra_faces:
        errors.append(f"face_blocks include unknown FACE IDs {extra_faces}")
    over_shared = sorted(face_id for face_id, owners in block_face_usage.items() if len(owners) > 2)
    if over_shared:
        errors.append(f"FACE IDs shared by more than two blocks: {over_shared}")

    block_reports = []
    for block_index, (block, ids) in enumerate(zip(blocks, block_shells), 1):
        stats = _surface_stats(ids, connectivity)
        block_errors = []
        if not stats["closed"]:
            block_errors.append("shell boundary is not closed")
        if not stats["connected"]:
            block_errors.append("shell boundary is not connected")
        for message in block_errors:
            errors.append(f"block {block_index}: {message}")
        block_reports.append({"block_index": block_index, "face_ids": block, "shell_ids": ids,
                              **stats, "errors": block_errors})

    exterior_face_ids = sorted(face_id for face_id in face_ids if len(block_face_usage.get(face_id, [])) == 1)
    exterior_shell_ids = sorted({shell_id for face_id in exterior_face_ids for shell_id in face_shells[face_id]})
    exterior = _surface_stats(exterior_shell_ids, connectivity)
    if not exterior["closed"]:
        errors.append("overall exterior skin is not closed")
    if not exterior["connected"]:
        errors.append("overall exterior skin is not connected")

    interfaces = []
    for left in range(1, len(blocks) + 1):
        for right in range(left + 1, len(blocks) + 1):
            shared_faces = sorted(face_id for face_id, owners in block_face_usage.items()
                                  if owners == [left, right])
            if not shared_faces:
                continue
            if any(i not in face_shells for i in shared_faces):
                continue  # Missing model faces are already reported above.
            interface_shells = sorted({shell_id for face_id in shared_faces for shell_id in face_shells[face_id]})
            common_shells = sorted(set(block_shells[left - 1]) & set(block_shells[right - 1]))
            common_nodes = sorted(set(block_reports[left - 1]["node_ids"]) & set(block_reports[right - 1]["node_ids"]))
            interface_nodes = sorted({node_id for shell_id in interface_shells for node_id in connectivity[shell_id]})
            verified = (all(face_shells[i] for i in shared_faces) and common_shells == interface_shells
                        and set(interface_nodes).issubset(common_nodes))
            if not verified:
                errors.append(f"blocks {left} and {right} do not share the complete interface mesh and nodes")
            interfaces.append({"block_indices": [left, right], "face_ids": shared_faces,
                               "shell_ids": interface_shells, "common_shell_ids": common_shells,
                               "interface_node_ids": interface_nodes, "common_node_ids": common_nodes,
                               "verified": verified})

    signature_payload = {
        "face_shells": [[face_id, face_shells[face_id]] for face_id in face_ids],
        "shell_connectivity": [[shell_id, connectivity[shell_id]] for shell_id in shell_ids],
        "node_positions": [[node_id, node_positions[node_id]] for node_id in sorted(node_positions)],
    }
    volume_report = _volume_readback(base, mesh, deck, volumes, cards, face_shells,
                                     block_shells, blocks)
    if volume_report["status"] == "mismatch":
        errors.append("existing VOLUME boundaries do not uniquely match all requested blocks")

    report = {
        "schema_version": 1,
        "deck": deck,
        "face_blocks": blocks,
        "model_scope": {"face_ids": face_ids, "shell_ids": shell_ids,
                        "node_ids": sorted(connected_nodes), "solid_ids": sorted(solids)},
        "mesh_signature": _digest(signature_payload),
        "blocks": block_reports,
        "exterior_skin": {"face_ids": exterior_face_ids, "shell_ids": exterior_shell_ids, **exterior},
        "interfaces": interfaces,
        "volumes": volume_report,
        "ready": not errors,
        "errors": errors,
    }
    return report, {"faces": faces, "shells": shells, "face_shells": face_shells,
                    "block_shells": block_shells, "volumes": volumes}


def plan(base, mesh, deck, params):
    """Read the complete shell mesh and check closed blocks, exterior and interfaces."""
    blocks = _normalize(params)
    report, _state = _capture(base, mesh, deck, blocks)
    return report


def apply(base, mesh, deck, params, planned):
    """Detect volumes from an unchanged full surface mesh and verify native boundaries."""
    blocks = _normalize(params)
    before, state = _capture(base, mesh, deck, blocks)
    if type(planned) is not dict or planned != before:
        raise ValueError("native region plan is stale; obtain a fresh read-only plan")
    if not before["ready"]:
        raise ValueError("native region preflight failed: " + "; ".join(before["errors"]))
    if state["volumes"]:
        raise ValueError("VolumesDetect is allowed only when the model has no existing VOLUME")

    returned = mesh.VolumesDetect(1, return_volumes=True, input_ents=[state["faces"][i] for i in before["model_scope"]["face_ids"]])
    if type(returned) not in (list, tuple):
        raise RuntimeError("VolumesDetect did not return the detected VOLUME entity list")
    returned_ids = sorted(_entity_id(entity, "VolumesDetect result") for entity in returned)

    after, after_state = _capture(base, mesh, deck, blocks)
    if after["mesh_signature"] != before["mesh_signature"]:
        raise RuntimeError("surface mesh changed during VolumesDetect; inspect and recover the model")
    actual_ids = sorted(after_state["volumes"])
    if returned_ids != actual_ids:
        raise RuntimeError("VolumesDetect return does not match the independently collected VOLUME inventory")
    if after["volumes"]["status"] != "matched":
        raise RuntimeError("GetVolumeBoundary did not independently match every detected VOLUME to one block")
    if len(returned_ids) != len(blocks):
        raise RuntimeError("detected VOLUME count does not match face_blocks")
    return {
        "ok": True,
        "native_api": "ansa.mesh.VolumesDetect",
        "boundary_readback_api": "ansa.mesh.GetVolumeBoundary",
        "detected_volume_ids": returned_ids,
        "volume_matches": after["volumes"]["matches"],
        "mesh_signature_before": before["mesh_signature"],
        "mesh_signature_after": after["mesh_signature"],
        "mesh_protected": True,
    }


__all__ = ["plan", "apply"]
