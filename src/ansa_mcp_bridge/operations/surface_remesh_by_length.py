"""Resize the native CAD perimeters and regenerate complete shell macros."""

from collections import Counter
from itertools import combinations
import math
import time

from ..deck_adapter import is_set_type, mesh_cards
from . import cons_seed, entity_catalog as catalog, geometry_features, inspection, mesh_scope, meshing, meshing_context
from . import model_features, perimeter_edit, structured_boundary
from . import structured_native as native, volume_meshing as guards
from . import surface_remesh, surface_remesh_audit as topology
from .geometry_features_iges import canonical_digest


_ELEMENTS = {"tria": {"CTRIA3"}, "quad": {"CQUAD4"}, "mixed": {"CTRIA3", "CQUAD4"}}
_MAX_SHELLS = 2000
_FACE_MESH_FIELDS = {"Elem.Length", "Meshed With", "Num.Trias", "Num.Quads"}
_HOLE_DERIVED_FIELDS = {"Diam./Size", "Eq. Diameter", "Size 2"}
_PART_MESH_AGGREGATES = {"Mass", "Area", "COG x", "COG y", "COG z"}


def _params(params):
    inspection._params(params, ("method", "deck", "faces", "target_length", "element_type", "backup_path"))
    if params["method"] != "remesh_by_length":
        raise ValueError("method must be remesh_by_length")
    deck = native._positive_int(params["deck"], "deck")
    faces = params["faces"]
    if type(faces) is not list or not 1 <= len(faces) <= 100:
        raise ValueError("provide 1..100 complete FACE conditions")
    for row in faces:
        inspection._params(row, ("id", "expected_fields", "expected_macro_id", "expected_shell_ids"))
        native._positive_int(row["expected_macro_id"], "expected_macro_id")
        native._id_list(row["expected_shell_ids"], "expected_shell_ids", _MAX_SHELLS)
        if type(row["expected_fields"]) is not dict or not row["expected_fields"]:
            raise ValueError("complete FACE expected_fields are required")
    face_ids = native._id_list([row["id"] for row in faces], "face_ids", 100)
    length = native._finite(params["target_length"], "target_length")
    if length <= 0:
        raise ValueError("target_length must be positive")
    if type(params["element_type"]) is not str or params["element_type"] not in _ELEMENTS:
        raise ValueError("element_type must be tria, quad or mixed")
    return {**params, "deck": deck, "target_length": length, "face_ids": sorted(face_ids)}


def _scope(state, base, mesh, constants, clean):
    request = {"deck": clean["deck"], "entity_type": "FACE", "entity_ids": clean["face_ids"]}
    scope = mesh_scope.capture(state, base, mesh, constants, request)
    if sorted(row["entity"]["id"] for row in scope["faces"]) != clean["face_ids"]:
        raise ValueError("include every CAD FACE sharing a perimeter with the target")
    if scope["volumes"] or scope["fe_perimeters"]:
        raise ValueError("length remesh does not support VOLUME or FE PERIMETER associations")
    if any(row["effective_macro_protection"]["value"] is not False for row in scope["faces"]):
        raise ValueError("target Macro is frozen or its protection is unknown")
    for row in scope["cons"]:
        if row["unexpanded_face_ids"] or row["effective_macro_protection"]["value"] is not False:
            raise ValueError("perimeter has protected or unselected FACE adjacency")
        fields = row["fields"]
        if fields.get("Frozen") != "NO" or fields.get("Collapsed") != "NO" or fields.get("Order of Nodes") != "1st":
            raise ValueError("length remesh requires unfrozen, noncollapsed first-order CONS")
    return scope


def _cad_support(base, deck, cons_rows):
    cons = {row["entity"]["id"] for row in cons_rows}
    hot_points = {}
    for ident in sorted(cons):
        edge, _ = catalog._get_entity(base, deck, "CONS", ident)
        points = mesh_scope._collect(base, deck, edge, "HOT POINT")
        for point_id, point in points.items():
            if point_id in hot_points:
                continue
            neighbors = mesh_scope._entities(base, deck, base.GetConsOfHotPoints(point), "CONS", "GetConsOfHotPoints")
            if not neighbors or ident not in neighbors:
                raise RuntimeError("native CONS/HOT POINT association is unavailable")
            hot_points[point_id] = set(neighbors)
    return {("CONS", ident) for ident in cons} | {
        ("HOT POINT", ident) for ident, neighbors in hot_points.items() if neighbors <= cons
    }


def _cad_exports(state, base, deck, face_ids):
    groups = [[], []]
    for kind in ("FACE", "CURVE"):
        for ident, entity in sorted(mesh_scope._collect(base, deck, None, kind).items()):
            if base.GetEntityPart(entity) is None:
                raise ValueError("CAD export requires explicit Part ownership")
            groups[int(kind == "FACE" and ident in face_ids)].append(entity)
    return [canonical_digest(geometry_features._export(state, base, group, {"scoped_export_calls": 0}))
            if group else None for group in groups]


def _mesh_summaries(records):
    cells, owner, faces = {}, {}, []
    for record in records:
        face_id = record["face_id"]
        if not record["membership_complete"]:
            raise ValueError(f"FACE {face_id} needs complete single-FACE Macro shell membership")
        rows = [{"id": s["id"], "element_type": s["type"], "node_ids": s["nodes"]} for s in record["shells"]]
        own_cells = topology._elements(rows)
        if own_cells.keys() & cells.keys():
            raise ValueError("a SHELL belongs to more than one selected FACE")
        _, boundary, neighbors = topology._edge_topology(own_cells)
        topology._require_edge_connected(own_cells, neighbors)
        cells.update(own_cells)
        owner.update(dict.fromkeys(own_cells, face_id))
        faces.append({"face_id": face_id, "shell_count": len(own_cells), "shell_ids": sorted(own_cells),
                      "boundary_loops": topology._boundary_loops(boundary),
                      "boundary_edges": len(boundary)})
    if len(cells) > _MAX_SHELLS:
        raise ValueError("target exceeds the 2000-SHELL budget")
    uses, _, _ = topology._edge_topology(cells)
    interfaces = {}
    for edge, uses_on_edge in uses.items():
        if len(uses_on_edge) == 2:
            pair = tuple(sorted(owner[item[2]] for item in uses_on_edge))
            if pair[0] != pair[1]:
                interfaces.setdefault(pair, set()).add(edge)
    return {"faces": faces, "interfaces": interfaces, "shell_ids": sorted(cells),
            "node_ids": sorted({i for cell in cells.values() for i in cell["node_ids"]}),
            "element_counts": dict(Counter(cell["element_type"] for cell in cells.values()))}


def _check_interfaces(scope, mesh_data):
    adjacent = {pair for row in scope["cons"] for pair in combinations(row["face_ids"], 2)}
    if mesh_data["interfaces"].keys() != adjacent:
        raise ValueError("shared mesh edges do not match the native CAD FACE adjacency")


def _shared_witness(base, deck, scope, *, include_points=False):
    boundaries = []
    for row in scope["cons"]:
        if len(row["face_ids"]) == 1:
            continue
        if len(row["face_ids"]) != 2:
            raise ValueError("shared CONS must belong to exactly two target FACEs")
        cons, _ = catalog._get_entity(base, deck, "CONS", row["entity"]["id"])
        boundary = cons_seed._boundary(base, deck, cons, include_points=include_points)
        if boundary["status"] != "supported":
            raise ValueError("shared CONS needs two native endpoints and first-order perimeter points")
        boundaries.append(boundary)
    return boundaries


def _verify_shared_edges(base, deck, scope, mesh_data):
    """Every shared CAD CONS must be covered by the full common shell-edge path."""
    covered = {}
    for boundary in _shared_witness(base, deck, scope, include_points=True):
        pair = tuple(boundary["face_ids"])
        points = {row["id"] for row in boundary["points"]}
        endpoints = set(boundary["endpoint_grid_ids"])
        edges = {edge for edge in mesh_data["interfaces"][pair] if set(edge) <= points}
        degree = Counter(node for edge in edges for node in edge)
        if degree != {node: 1 if node in endpoints else 2 for node in points}:
            raise RuntimeError("native shared CONS subdivision is not fully connected by common shell edges")
        pending = [min(endpoints)]
        reached = set()
        while pending:
            node = pending.pop()
            if node in reached:
                continue
            reached.add(node)
            pending.extend(edge[1] if edge[0] == node else edge[0] for edge in edges if node in edge)
        if reached != points or covered.setdefault(pair, set()) & edges:
            raise RuntimeError("shared CONS shell-edge path is disconnected or has ambiguous ownership")
        covered[pair].update(edges)
    if covered != mesh_data["interfaces"]:
        raise RuntimeError("a common shell edge is not accounted for by shared CAD CONS")


def _fe_keys(data, deck, constants=None):
    return surface_remesh._fe_keys(data, deck, constants)


def _check_definitions(rows, records, data, deck, constants=None):
    cards = mesh_cards(deck, constants)
    for record in records:
        assignments = rows[("FACE", record["face_id"])]["assignments"]
        if assignments["__part__"] is None or assignments["__prop__"] is None:
            raise ValueError("target FACE requires explicit Part and shell property ownership")
        for shell in record["shells"]:
            row = rows[(cards.shell_type, shell["id"])]
            surface_remesh._shell_definition(row, deck, constants)
            if row["part_id"] != assignments["__part__"] or shell["property_id"] != assignments["__prop__"]:
                raise ValueError("SHELL Part or property differs from its source FACE")
    for ident in data["node_ids"]:
        surface_remesh._shell_node_definition(
            {"card": rows[(cards.node_type, ident)]}, deck, constants
        )


def _feature_witness(base, deck, rows, mesh_data, cad_support, constants=None):
    """Protect native Feature membership, including references absent from its card."""
    cards = mesh_cards(deck, constants)
    parts = [catalog._get_entity(base, deck, kind, ident)
             for kind, ident in sorted(rows) if kind == "ANSAPART"]
    handler = base.FeatureHandler([part for part, _ in parts])
    statuses, entries = model_features._inventory(base, deck, parts, handler)
    if any(row["query_status"] != "ok" or row["errors"] for row in statuses):
        raise ValueError("Feature membership inventory is incomplete")
    result, derived = {}, []
    replaceable_fe = _fe_keys(mesh_data, deck, constants)
    macromesh = {row["face_id"]: set(row["shell_ids"]) for row in mesh_data["faces"]}
    for part_id, ref, entity in entries:
        key = (part_id, ref["type"], ref["id"])
        members = guards._collect(base, deck, "__ALL_ENTITIES__", container=entity)
        if not members:
            raise ValueError("Feature contents are not readable: " + str(key))
        member_keys = {(value["type"], value["id"]) for _, value in members}
        attached = member_keys & replaceable_fe
        if attached:
            if ref["type"] != "FILLET" or any(kind != cards.shell_type for kind, _ in attached):
                raise ValueError("Feature references replaceable SHELL or GRID: " + str(key))
            direct = {ident for kind, ident in member_keys if kind == "FACE"}
            if (not direct or not direct <= macromesh.keys()
                    or any(rows[("FACE", ident)]["assignments"]["__part__"] != part_id for ident in direct)
                    or set().union(*(macromesh[ident] for ident in direct)) != {
                        ident for kind, ident in member_keys if kind == cards.shell_type
                    }):
                raise ValueError("FILLET SHELL members are not its complete native CAD macro mesh")
            member_keys -= attached
        card = guards._read_full_card(base, deck, entity, ref, "Feature")
        round_hole = (ref["type"] == "HOLE 2D" and card["fields"].get("Shape") == "Round"
                      and member_keys <= cad_support and all(kind == "CONS" for kind, _ in member_keys))
        washer = None
        if round_hole:
            derived.extend({"feature": ref, "field": name, "value": card["fields"].pop(name)}
                           for name in sorted(_HOLE_DERIVED_FIELDS & card["fields"].keys()))
            washer = card["fields"].pop("Washer", None)
        result[key] = {"card": card, "members": sorted(member_keys), "has_derived_shells": bool(attached),
                       "round_hole": round_hole, "washer": washer}
    return result, derived


def _verify_features(base, deck, prepared, features, scope, result):
    old = prepared["features"]
    if old.keys() != features.keys():
        raise RuntimeError("native remesh changed Feature inventory or Part ownership")
    old_cons = {row["entity"]["id"]: tuple(row["face_ids"]) for row in prepared["scope"]["cons"]}
    new_cons = {row["entity"]["id"]: tuple(row["face_ids"]) for row in scope["cons"]}
    changes, claimed = [], set()
    for key, before in old.items():
        after = features[key]
        if before == after:
            continue
        if (before["card"] != after["card"] or before["has_derived_shells"] != after["has_derived_shells"]
                or not before["round_hole"] or not after["round_hole"]):
            raise RuntimeError("native remesh changed a protected Feature definition or membership: " + str(key))
        old_ids = {ident for _, ident in before["members"]}
        new_ids = {ident for _, ident in after["members"]}
        added = new_ids - old_ids
        hosts = {old_cons[ident] for ident in old_ids}
        if (len(hosts) != 1 or len(next(iter(hosts))) != 1 or not old_ids <= new_ids
                or {new_cons[ident] for ident in new_ids} != hosts or added & (old_cons.keys() | claimed)):
            raise RuntimeError("round hole gained, lost or moved a protected CAD member: " + str(key))
        if before["washer"] != after["washer"] and (before["washer"], after["washer"]) != ("YES", "NO"):
            raise RuntimeError("round hole had an unexpected Washer state transition: " + str(key))
        if added:
            edges = set()
            for ident in new_ids:
                cons, _ = catalog._get_entity(base, deck, "CONS", ident)
                ends = mesh_scope._collect(base, deck, cons, "HOT POINT")
                if len(ends) != 2:
                    raise RuntimeError("subdivided hole CONS needs two native endpoints: " + str(key))
                edges.add(tuple(sorted(ends)))
            if len(edges) != len(new_ids) or topology._boundary_loops(edges) != 1:
                raise RuntimeError("subdivided hole CONS does not preserve one closed loop: " + str(key))
        claimed.update(added)
        changes.append({"part_id": key[0], "type": key[1], "id": key[2], "subdivision_cons_added": sorted(added),
                        "washer_before": before["washer"], "washer_after": after["washer"]})
    result["round_hole_mesh_changes"] = changes


def _node_matching_tolerance(base):
    settings = base.BCSettingsGetValues(["ntolerance"])
    raw = settings.get("ntolerance") if isinstance(settings, dict) else None
    try:
        value = float(raw) if type(raw) in (str, float, int) else math.nan
    except (ValueError, OverflowError):
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        raise ValueError("active ANSA node matching tolerance (ntolerance) is unavailable")
    return value


def _preflight(state, base, mesh, constants, clean):
    deck = clean["deck"]
    native._check_structured_deck(constants, deck)
    cards = mesh_cards(deck, constants)
    context = guards._execution_context(state, deck, tool="mesh_surface")
    if base.GetLengthUnits() != "millimeter":
        raise ValueError("length remesh currently requires a model in millimeters")
    node_tolerance = _node_matching_tolerance(base)
    surface_remesh._membership_gate(base, deck)
    backup = native._backup_preflight(base, clean)
    scope = _scope(state, base, mesh, constants, clean)
    _shared_witness(base, deck, scope)
    handles = []
    for condition in sorted(clean["faces"], key=lambda row: row["id"]):
        ident = condition["id"]
        face, snap, ids = meshing._face_snapshot(base, mesh, deck, ident)
        if (snap["macro_face_ids"] != [ident] or snap["macro"]["id"] != condition["expected_macro_id"]
                or ids != sorted(condition["expected_shell_ids"])
                or not catalog._strict_equal(snap["fields"], condition["expected_fields"])):
            raise ValueError("complete FACE fields, Macro or SHELL conditions changed")
        handles.append(face)
    records, _ = surface_remesh._capture_membership(
        base, mesh, constants, deck, clean["face_ids"]
    )
    mesh_data = _mesh_summaries(records)
    _check_interfaces(scope, mesh_data)
    length = clean["target_length"]
    estimate = 4 * sum(record["cad_area"] for record in records) / length / length
    if not math.isfinite(estimate) or estimate > _MAX_SHELLS:
        raise ValueError("requested size exceeds the 2000-SHELL reservation budget")
    shell_keys = {(cards.shell_type, i) for i in mesh_data["shell_ids"]}
    for node in scope["nodes"]:
        if any((ref["type"], ref["id"]) not in shell_keys for ref in node["attached_entities"]):
            raise ValueError("a target GRID is attached to an outside entity or boundary condition")
    snapshot = native._capture_scope(base, deck)
    rows = native._scope_map(snapshot)
    _check_definitions(rows, records, mesh_data, deck, constants)
    support = _cad_support(base, deck, scope["cons"])
    replaceable_fe = _fe_keys(mesh_data, deck, constants)
    features, derived = _feature_witness(base, deck, rows, mesh_data, support, constants)
    refs = surface_remesh._reference_index(
        base, deck, snapshot, replaceable_fe, constants
    )
    source_keys = {("FACE", ident) for ident in clean["face_ids"]}
    feature_keys = {(kind, ident) for _, kind, ident in features}
    for key, linked in refs.items():
        if key not in support | source_keys | feature_keys and key[0] != "ANSAPART" and support.intersection(linked):
            raise ValueError("protected entity references replaceable CAD perimeters or hot points: " + str(key))
    for key in refs:
        if is_set_type(key[0]):
            entity, _ = catalog._get_entity(base, deck, *key)
            for kind in ("CONS", "HOT POINT"):
                if any((kind, ident) in support for ident in mesh_scope._collect(base, deck, entity, kind)):
                    raise ValueError("SET contains replaceable CAD perimeters or hot points: " + str(key))
    exports = _cad_exports(state, base, deck, clean["face_ids"])
    for name in ("ApplyNewLengthToMacros", "Mesh"):
        inspection._require_api(mesh, name, "length remesh")
    guards._same_context(state, deck, context, tool="mesh_surface")
    return {"context": context, "snapshot": snapshot, "rows": rows, "backup": backup,
            "scope": scope, "faces": handles, "mesh": mesh_data, "support": support, "exports": exports,
            "features": features, "feature_derived": derived, "node_tolerance": node_tolerance}


def _set_mode(base, value):
    if base.BCSettingsSetValues({"mesh_change_option": value}) != 0:
        raise RuntimeError("ANSA rejected mesh_change_option=" + value)
    if base.BCSettingsGetValues(["mesh_change_option"]).get("mesh_change_option") != value:
        raise RuntimeError("ANSA did not confirm mesh_change_option=" + value)


def _invoke(state, base, mesh, constants, clean, prepared, result):
    deck, length = clean["deck"], clean["target_length"]
    guards._same_context(state, deck, prepared["context"], tool="mesh_surface")
    if base.GetLengthUnits() != "millimeter":
        raise RuntimeError("model length units changed before remesh")
    entities = [catalog._get_entity(base, deck, "CONS", row["entity"]["id"])[0]
                for row in prepared["scope"]["cons"]]
    _set_mode(base, "macro perimeters")
    result["api_called"] = True
    result["perimeter_status"] = mesh.ApplyNewLengthToMacros(format(length, ".15g"), entities, False)
    spaced = _scope(state, base, mesh, constants, clean)
    if any(row["shell_ids"] for row in spaced["macros"]):
        raise RuntimeError("perimeter resizing did not clear the target old shell mesh")
    result["spaced_cons_ids"] = [row["entity"]["id"] for row in spaced["cons"]]
    if not spaced["cons"] or any(not math.isclose(native._finite(row["fields"].get("Elem.Length"), "CONS Elem.Length"),
                                                   length, rel_tol=1e-12, abs_tol=0)
                                 for row in spaced["cons"]):
        raise RuntimeError("ANSA did not confirm the target length on all resized CONS")
    guards._same_context(state, deck, prepared["context"], tool="mesh_surface")
    _set_mode(base, "mesh")
    result["mesh_status"] = mesh.Mesh(prepared["faces"])
    if type(result["mesh_status"]) is not int or result["mesh_status"] != 1:
        raise RuntimeError("native Mesh did not accept the selected faces")


def _stable_face(row):
    return {**row, "fields": {k: v for k, v in row["fields"].items() if k not in _FACE_MESH_FIELDS},
            "geometry": {"bounds": row["geometry"]["bounds"], "normal": row["geometry"]["normal"]}}


def _verify(state, base, mesh, calc, constants, clean, prepared, result):
    deck = clean["deck"]
    cards = mesh_cards(deck, constants)
    guards._same_context(state, deck, prepared["context"], tool="mesh_surface")
    scope = _scope(state, base, mesh, constants, clean)
    records, faces = surface_remesh._capture_membership(
        base, mesh, constants, deck, clean["face_ids"]
    )
    mesh_data = _mesh_summaries(records)
    result.update(result_shell_ids=mesh_data["shell_ids"], element_counts=mesh_data["element_counts"],
                  faces_after=mesh_data["faces"], shared_edges=[{"face_ids": list(pair), "count": len(edges)}
                                                              for pair, edges in sorted(mesh_data["interfaces"].items())])
    _check_interfaces(scope, mesh_data)
    if mesh_data["interfaces"].keys() != prepared["mesh"]["interfaces"].keys():
        raise RuntimeError("CAD/FE interface pairs changed during remesh")
    if [r["boundary_loops"] for r in mesh_data["faces"]] != [r["boundary_loops"] for r in prepared["mesh"]["faces"]]:
        raise RuntimeError("per-FACE shell boundary loop counts changed")
    if mesh_data["element_counts"].keys() - _ELEMENTS[clean["element_type"]]:
        raise RuntimeError("native output did not match the requested shell types")
    _verify_shared_edges(base, deck, scope, mesh_data)
    snapshot = native._capture_scope(base, deck)
    before, after = prepared["rows"], native._scope_map(snapshot)
    _check_definitions(after, records, mesh_data, deck, constants)
    for ident in clean["face_ids"]:
        key = ("FACE", ident)
        if not catalog._strict_equal(_stable_face(before[key]), _stable_face(after[key])):
            raise RuntimeError(f"selected FACE {ident} identity, definition, bounds or orientation changed")
    support = _cad_support(base, deck, scope["cons"])
    features, derived = _feature_witness(
        base, deck, after, mesh_data, support, constants
    )
    _verify_features(base, deck, prepared, features, scope, result)
    result["feature_derived_fields"] = {"before": prepared["feature_derived"], "after": derived}
    old_changes = _fe_keys(prepared["mesh"], deck, constants) | prepared["support"]
    new_changes = _fe_keys(mesh_data, deck, constants) | support
    stable = before.keys() - old_changes
    ignored_faces = {("FACE", ident) for ident in clean["face_ids"]}
    feature_keys = {(kind, ident) for _, kind, ident in features}
    target_parts = {("ANSAPART", before[key]["assignments"]["__part__"]) for key in ignored_faces}
    errors, part_changes = [], []
    for key in sorted(stable - ignored_faces - feature_keys):
        old_row, new_row = before[key], after.get(key)
        if key in target_parts and new_row is not None:
            old_fields, new_fields = old_row["fields"].copy(), new_row["fields"].copy()
            for field in sorted(_PART_MESH_AGGREGATES & old_fields.keys() & new_fields.keys()):
                old_value, new_value = old_fields.pop(field), new_fields.pop(field)
                if not catalog._strict_equal(old_value, new_value):
                    part_changes.append({"part_id": key[1], "field": field, "before": old_value, "after": new_value})
            old_row, new_row = {**old_row, "fields": old_fields}, {**new_row, "fields": new_fields}
        if not catalog._strict_equal(old_row, new_row):
            errors.append(key)
    result["part_mesh_aggregates_changed"] = part_changes
    if errors or after.keys() - before.keys() - new_changes or (after.keys() & old_changes) - new_changes:
        result["scope_differences"] = {"protected_changed": errors[:20],
                                       "unowned_added": sorted(after.keys() - before.keys() - new_changes)[:20],
                                       "unowned_remaining": sorted((after.keys() & old_changes) - new_changes)[:20]}
        raise RuntimeError("native remesh changed protected entities or left unowned entities")
    if stable & new_changes:
        raise RuntimeError("target mesh or resized perimeter acquired an outside entity")
    old_outside, old_target = prepared["exports"]
    outside, target = _cad_exports(state, base, deck, clean["face_ids"])
    if old_outside != outside:
        raise RuntimeError("CAD export changed outside the selected FACE scope")
    result["selected_cad_export_unchanged"] = old_target == target
    if not result["selected_cad_export_unchanged"]:
        raise RuntimeError("selected FACE CAD export changed during shell remesh")
    nodes = native._read_grids(base, deck, mesh_data["node_ids"])
    tolerance = prepared["node_tolerance"]
    if _node_matching_tolerance(base) != tolerance:
        raise RuntimeError("the native node matching tolerance changed during remesh")
    projections = structured_boundary.measure_nodes(base, calc, deck, {"nodes": nodes}, records, faces,
                                                    tolerance)
    result["node_projection"] = {key: value for key, value in projections.items() if key != "rows"}
    result["node_projection"]["tolerance_source"] = "ANSA ntolerance"
    if projections["status"] != "pass":
        raise RuntimeError("complete node-to-source-FACE projection was not verified")
    result.update(scope_verified=True, coverage_verified=True, interfaces_verified=True,
                  continuous_surface_coverage_proven=False,
                  cons_count_before=len(prepared["scope"]["cons"]), cons_count_after=len(scope["cons"]))


def apply(state, base, mesh, calc, constants, params):
    """Execute a single backed-up remesh request on the owning ANSA main thread."""
    state.assert_main()
    started = time.monotonic()
    result = {"ok": False, "tool": "mesh_surface", "method": "remesh_by_length", "api_called": False,
              "backup_attempted": False, "scope_verified": False, "coverage_verified": False,
              "interfaces_verified": False, "context_result": {}, "timings_ms": {}}
    prepared = None
    try:
        clean = _params(params)
        result.update(deck=clean["deck"], face_ids=clean["face_ids"], target_length=clean["target_length"],
                      element_type=clean["element_type"])
        prepared = _preflight(state, base, mesh, constants, clean)
        result["shell_count_before"] = len(prepared["mesh"]["shell_ids"])
        result["timings_ms"]["preflight"] = (time.monotonic() - started) * 1000
        phase = time.monotonic()
        result["backup_attempted"] = True
        result["backup"] = native._verify_backup(base, constants, *prepared["backup"])
        guards._same_context(state, clean["deck"], prepared["context"], tool="mesh_surface")
        if (native._capture_scope(base, clean["deck"]) != prepared["snapshot"]
                or _scope(state, base, mesh, constants, clean)["scope_sha256"] != prepared["scope"]["scope_sha256"]):
            raise RuntimeError("model or relationships changed during backup")
        if _feature_witness(
                base, clean["deck"], prepared["rows"], prepared["mesh"],
                prepared["support"], constants)[0] != prepared["features"]:
            raise RuntimeError("Feature membership changed during backup")
        result["timings_ms"]["backup"] = (time.monotonic() - phase) * 1000
        phase = time.monotonic()
        meshing_context.run_with_context(state, base, mesh, clean["target_length"],
                                         lambda: _invoke(state, base, mesh, constants, clean, prepared, result),
                                         result["context_result"], element_type=clean["element_type"].capitalize())
        result["timings_ms"]["native_and_context"] = (time.monotonic() - phase) * 1000
        phase = time.monotonic()
        _verify(state, base, mesh, calc, constants, clean, prepared, result)
        result["timings_ms"]["verification"] = (time.monotonic() - phase) * 1000
        if result["context_result"].get("restored") is not True:
            raise RuntimeError("meshing configuration restoration was not verified")
        result["ok"] = True
    except Exception as exc:
        result["error"] = native._error_text(exc)
        if prepared is not None and result["api_called"]:
            try:
                guards._same_context(state, clean["deck"], prepared["context"], tool="mesh_surface")
                result["observed_faces"] = [meshing._face_snapshot(base, mesh, clean["deck"], i)[1] for i in clean["face_ids"]]
            except Exception as observation:
                result["observation_error"] = native._error_text(observation)
    result["possible_effects"] = result["backup_attempted"] or result["api_called"]
    result["recovery_required"] = not result["ok"] and result["possible_effects"]
    result["timings_ms"]["total"] = (time.monotonic() - started) * 1000
    return result
