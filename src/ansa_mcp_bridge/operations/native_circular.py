"""Guarded native O-grid meshing for one explicitly selected circular FACE."""

from collections import Counter, defaultdict
import hashlib
import json
import math

from ..deck_adapter import mesh_cards
from . import entity_catalog as catalog
from . import structured_native as native
from . import volume_meshing as guards


_MAX_EDGES_PER_CONS = 100
_MAX_SHELLS = 50000
_MAX_NODES = 100000
_SHELL_TYPES = {"CTRIA3", "CQUAD4"}


def _params(params):
    if type(params) is not dict:
        raise TypeError("params must be an object")
    required = {"face_id", "edges_per_cons", "radius_tol"}
    missing, extra = required - params.keys(), params.keys() - required
    if missing:
        raise ValueError("params missing key(s): " + ", ".join(sorted(missing)))
    if extra:
        raise ValueError("params has unsupported key(s): " + ", ".join(sorted(extra)))
    face_id = params["face_id"]
    edges = params["edges_per_cons"]
    radius = params["radius_tol"]
    if type(face_id) is not int or face_id <= 0:
        raise ValueError("face_id must be a positive integer")
    if type(edges) is not int or not 2 <= edges <= _MAX_EDGES_PER_CONS:
        raise ValueError(f"edges_per_cons must be an integer from 2 to {_MAX_EDGES_PER_CONS}")
    if type(radius) not in (int, float) or not math.isfinite(radius) or not 0 < radius <= 100:
        raise ValueError("radius_tol must be a finite percentage in (0, 100]")
    return {"face_id": face_id, "edges_per_cons": edges, "radius_tol": float(radius)}


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _collect(base, deck, kind, container=None, *, zero_empty=False):
    values = base.CollectEntities(deck, container, kind,
                                  filter_visible=False, hidden_entities=True)
    if zero_empty and type(values) is int and values == 0:
        return []
    if type(values) not in (list, tuple):
        raise RuntimeError(f"CollectEntities {kind} did not return a complete entity list")
    if len(values) > (_MAX_SHELLS if kind in ("SHELL", "ELEMENT_SHELL") else _MAX_NODES):
        raise ValueError(f"{kind} protection exceeds the entity limit")
    found = {}
    for entity in values:
        reference = catalog._entity_reference(base, deck, entity, kind)
        if reference["id"] in found:
            raise RuntimeError(f"CollectEntities {kind} returned duplicate identities")
        found[reference["id"]] = entity
    return [found[ident] for ident in sorted(found)]


def _members(mesh, face, deck, label):
    values = mesh.GetMacroShells([face])
    if type(values) is int and values == 0:
        return []
    if type(values) not in (list, tuple):
        raise RuntimeError(label + " did not return a complete shell list")
    ids = []
    for entity in values:
        ident = getattr(entity, "_id", None)
        if type(ident) is not int or ident <= 0:
            raise RuntimeError(label + " returned an invalid shell identity")
        ids.append(ident)
    if len(ids) != len(set(ids)):
        raise RuntimeError(label + " returned duplicate shells")
    return sorted(ids)


def _card(base, deck, entity, expected_type, label):
    reference = catalog._entity_reference(base, deck, entity, expected_type)
    row = guards._read_full_card(base, deck, entity, reference, label, omit_derived=True)
    if type(row) is not dict or type(row.get("fields")) is not dict:
        raise RuntimeError(label + " has no complete readable card")
    return row


def _scope_snapshot(base, deck, cards):
    shells = _collect(base, deck, cards.shell_type)
    nodes = _collect(base, deck, cards.node_type)
    shell_rows = [_card(base, deck, entity, cards.shell_type,
                        f"protected SHELL {entity._id}") for entity in shells]
    node_rows = [_card(base, deck, entity, cards.node_type,
                      f"protected {cards.node_type} {entity._id}") for entity in nodes]
    return {
        "shell_ids": [entity._id for entity in shells],
        "shell_sha256": _digest(shell_rows),
        "node_ids": [entity._id for entity in nodes],
        "node_sha256": _digest(node_rows),
        "_shell_rows": shell_rows,
        "_node_rows": node_rows,
    }


def _num_nodes(card, cons_id):
    fields = card.get("fields", {})
    labels = card.get("card_fields", ())
    if "Num. of Nodes" not in labels or "Num. of Nodes" not in fields:
        raise NotImplementedError(f"CONS {cons_id} has no readable Num. of Nodes field")
    value = fields["Num. of Nodes"]
    if type(value) is int and value >= 0:
        return value
    if type(value) is str and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise ValueError(f"CONS {cons_id} Num. of Nodes is not a nonnegative integer")


def _inspect(base, mesh, deck, params):
    clean = _params(params)
    cards = mesh_cards(deck)
    face, face_ref = catalog._get_entity(base, deck, "FACE", clean["face_id"])
    if face_ref["id"] != clean["face_id"]:
        raise RuntimeError("FACE lookup returned a mismatched identity")
    macro = base.GetFaceMacro(face)
    if macro is None:
        raise ValueError("selected FACE has no readable native Macro")
    macro_faces = base.GetFacesOfMacros([macro])
    if type(macro_faces) not in (list, tuple):
        raise RuntimeError("native Macro FACE membership is unreadable")
    macro_face_ids = sorted(catalog._entity_reference(base, deck, item, "FACE")["id"]
                            for item in macro_faces)
    if macro_face_ids != [clean["face_id"]]:
        raise ValueError("native circular meshing requires a Macro containing only the selected FACE")
    if _members(mesh, face, deck, "selected FACE"):
        raise ValueError("selected FACE is already meshed")

    cons = _collect(base, deck, "CONS", face)
    if len(cons) != 4:
        raise ValueError("verified circular O-grid support requires exactly four boundary CONS")
    face_id = clean["face_id"]
    boundary, neighbor_rows = [], {}
    for edge in cons:
        ident = edge._id
        card = _card(base, deck, edge, "CONS", f"boundary CONS {ident}")
        fields = card["fields"]
        if fields.get("Frozen") != "NO" or fields.get("Collapsed") != "NO":
            raise ValueError("Circular meshing requires unfrozen, non-collapsed CONS")
        current_segments = _num_nodes(card, ident) + 1
        adjacent = base.GetFacesOfCons(edge)
        if type(adjacent) not in (list, tuple):
            raise RuntimeError(f"CONS {ident} FACE adjacency is unreadable")
        adjacent_ids = sorted(catalog._entity_reference(base, deck, item, "FACE")["id"]
                              for item in adjacent)
        if face_id not in adjacent_ids or len(adjacent_ids) != len(set(adjacent_ids)):
            raise ValueError(f"CONS {ident} does not have a unique selected-FACE adjacency")
        boundary.append({"cons_id": ident, "face_ids": adjacent_ids,
                         "segments_before": current_segments, "card": card})
        for neighbor_id in adjacent_ids:
            if neighbor_id == face_id:
                continue
            neighbor, _ = catalog._get_entity(base, deck, "FACE", neighbor_id)
            shell_ids = _members(mesh, neighbor, deck, f"neighbor FACE {neighbor_id}")
            if shell_ids and current_segments != clean["edges_per_cons"]:
                raise ValueError(
                    f"CONS {ident} is shared with meshed FACE {neighbor_id}; "
                    "requested segments must match its existing boundary"
                )
            row = neighbor_rows.setdefault(neighbor_id, {"face_id": neighbor_id,
                                                          "shell_ids": shell_ids,
                                                          "shell_node_ids": []})
            if row["shell_ids"] != shell_ids:
                raise RuntimeError(f"neighbor FACE {neighbor_id} mesh membership changed during planning")

    radii = [row["card"]["fields"].get("Min Radius") for row in boundary]
    lengths = [row["card"]["fields"].get("Length") for row in boundary]
    if not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in radii + lengths):
        raise ValueError("Four circular arcs with measurable positive radii are required")
    radius = sum(lengths) / (2 * math.pi)
    if any(abs(x - radius) > radius * clean["radius_tol"] / 100 for x in radii):
        raise ValueError("CONS radii are inconsistent with a circular perimeter")
    neighbor_shell_ids = sorted({ident for row in neighbor_rows.values() for ident in row["shell_ids"]})
    if neighbor_shell_ids:
        rows = native._read_elements(base, deck, "SHELL", neighbor_shell_ids, _SHELL_TYPES)
        nodes_by_shell = {row["id"]: set(row["nodes"]) for row in rows}
        for row in neighbor_rows.values():
            row["shell_node_ids"] = sorted({node for shell_id in row["shell_ids"]
                                             for node in nodes_by_shell[shell_id]})

    scope = _scope_snapshot(base, deck, cards)
    snapshot = {key: scope[key] for key in ("shell_ids", "shell_sha256", "node_ids", "node_sha256")}
    prepared = {
        "deck": deck,
        "face_id": face_id,
        "macro_id": catalog._entity_reference(base, deck, macro, "FACE")["id"],
        "edges_per_cons": clean["edges_per_cons"],
        "radius_tol": clean["radius_tol"],
        "boundary": sorted(boundary, key=lambda row: row["cons_id"]),
        "neighbors": [neighbor_rows[ident] for ident in sorted(neighbor_rows)],
        "protected_mesh": snapshot,
    }
    return prepared, face, cons, cards


def plan(base, mesh, deck, params):
    """Capture one unmeshed four-CONS FACE and all existing shell/node protection."""
    prepared, _, _, _ = _inspect(base, mesh, deck, params)
    return prepared


def _assert_old_mesh_unchanged(before, after, field):
    old_ids = set(before[field + "_ids"])
    new_ids = set(after[field + "_ids"])
    if not old_ids <= new_ids:
        raise RuntimeError(f"native circular mesh removed protected {field}")
    existing = [row for row in after["_" + field + "_rows"] if row["entity"]["id"] in old_ids]
    if _digest(existing) != before[field + "_sha256"]:
        raise RuntimeError(f"native circular mesh changed a protected existing {field} card")
    return sorted(new_ids - old_ids)


def _boundary_chains(quads, nodes, corners, segments):
    """Recover actual outer node chains; CONS collection alone can omit endpoints."""
    counts = Counter()
    for row in quads:
        ids = row["nodes"]
        counts.update(tuple(sorted(edge)) for edge in zip(ids, ids[1:] + ids[:1]))
    boundary = defaultdict(set)
    for (a, b), n in counts.items():
        if n == 1:
            boundary[a].add(b)
            boundary[b].add(a)
        elif n != 2:
            raise RuntimeError("Non-manifold circular mesh edge")
    if len(boundary) != 4 * segments or any(len(v) != 2 for v in boundary.values()):
        raise RuntimeError("Circular perimeter edge count or connectivity differs")
    xyz = {row["id"]: row["xyz"] for row in nodes}
    def locate(point):
        found = [i for i in boundary if math.dist(point, xyz[i]) <= 1e-5]
        if len(found) != 1:
            raise RuntimeError("Cannot uniquely locate HOT POINT on mesh perimeter")
        return found[0]
    ends = {k: [locate(p) for p in pair] for k, pair in corners.items()}
    vertices = Counter(i for pair in ends.values() for i in pair)
    if len(vertices) != 4 or set(vertices.values()) != {2}:
        raise RuntimeError("Expected four connected circular arc endpoints")
    chains = {}
    for key, (start, end) in ends.items():
        for neighbor in boundary[start]:
            chain = [start, neighbor]
            while chain[-1] not in vertices and len(chain) <= segments:
                chain.append(next(iter(boundary[chain[-1]] - {chain[-2]})))
            if chain[-1] == end and len(chain) == segments + 1:
                chains[key] = chain
    if len(chains) != 4 or set().union(*map(set, chains.values())) != set(boundary):
        raise RuntimeError("Boundary node chains do not match the requested arc divisions")
    return chains


def _verify_after(base, mesh, deck, clean, prepared, face, cons, cards, returned):
    if type(returned) not in (list, tuple):
        raise RuntimeError("CreateCircularMesh returned no meshed entity list")
    returned_ids = [catalog._entity_reference(base, deck, item, "FACE")["id"] for item in returned]
    if returned_ids != [clean["face_id"]]:
        raise RuntimeError("CreateCircularMesh did not report exactly the selected FACE")

    after = _scope_snapshot(base, deck, cards)
    before = prepared["protected_mesh"]
    new_shell_ids = _assert_old_mesh_unchanged(before, after, "shell")
    new_node_ids = _assert_old_mesh_unchanged(before, after, "node")
    target_shell_ids = _members(mesh, face, deck, "meshed selected FACE")
    if not new_shell_ids or target_shell_ids != new_shell_ids:
        raise RuntimeError("new SHELL inventory does not exactly match the selected FACE membership")

    quads = native._read_elements(base, deck, "SHELL", new_shell_ids, {"CQUAD4"})
    if not quads or any(row["type"] != "CQUAD4" or len(row["nodes"]) != 4 for row in quads):
        raise RuntimeError("native circular O-grid did not produce only complete CQUAD4 elements")
    quad_node_ids = {node for row in quads for node in row["nodes"]}
    if quad_node_ids - set(after["node_ids"]) or (quad_node_ids - set(before["node_ids"])) != set(new_node_ids):
        raise RuntimeError("new GRID inventory does not exactly match the generated quadrilateral connectivity")
    nodes = native._read_grids(base, deck, sorted(quad_node_ids))

    corners = {e._id: [list(pt.position) for pt in base.CollectEntities(deck, e, "HOT POINT")] for e in cons}
    chains = _boundary_chains(quads, nodes, corners, clean["edges_per_cons"])
    boundaries = []
    for edge in sorted(cons, key=lambda entity: entity._id):
        before_row = next(row for row in prepared["boundary"] if row["cons_id"] == edge._id)
        after_card = _card(base, deck, edge, "CONS", f"readback boundary CONS {edge._id}")
        old_card = before_row["card"]
        old_fields = dict(old_card["fields"])
        new_fields = dict(after_card["fields"])
        # Endpoint tangents and element pitch are derived from the new discretization.
        for key in ("Num. of Nodes", "Start Vector", "End Vector", "Elem.Length"):
            old_fields.pop(key, None)
            new_fields.pop(key, None)
        if (old_card.get("card_fields") != after_card.get("card_fields")
                or old_fields != new_fields
                or _num_nodes(after_card, edge._id) != clean["edges_per_cons"] - 1):
            changed = [k for k in old_fields if old_fields[k] != new_fields.get(k)]
            raise RuntimeError(f"boundary CONS {edge._id} card or count differs: {changed}")
        point_ids = chains[edge._id]
        for neighbor in prepared["neighbors"]:
            if edge._id in {row["cons_id"] for row in prepared["boundary"]
                            if neighbor["face_id"] in row["face_ids"]} and neighbor["shell_ids"]:
                if not set(point_ids) <= set(neighbor["shell_node_ids"]):
                    raise RuntimeError(f"boundary CONS {edge._id} no longer shares nodes with meshed FACE {neighbor['face_id']}")
        boundaries.append({"cons_id": edge._id, "segments": clean["edges_per_cons"],
                            "node_ids": point_ids})

    for neighbor in prepared["neighbors"]:
        current, _ = catalog._get_entity(base, deck, "FACE", neighbor["face_id"])
        if _members(mesh, current, deck, f"protected neighbor FACE {neighbor['face_id']}") != neighbor["shell_ids"]:
            raise RuntimeError(f"native circular mesh changed neighbor FACE {neighbor['face_id']} membership")

    return {
        "ok": True,
        "status": "meshed",
        "face_id": clean["face_id"],
        "macro_id": prepared["macro_id"],
        "pattern": "o-grid",
        "quad_count": len(quads),
        "quad_elements": quads,
        "node_count": len(nodes),
        "nodes": nodes,
        "boundary": boundaries,
        "protected_existing_shell_count": len(before["shell_ids"]),
        "protected_existing_node_count": len(before["node_ids"]),
        "neighbor_faces_preserved": [row["face_id"] for row in prepared["neighbors"]],
        "new_shell_ids": new_shell_ids,
        "new_node_ids": new_node_ids,
    }


def apply(base, mesh, deck, params, prepared):
    """Assign native perimeter counts, create one O-grid, and verify its full scope."""
    clean = _params(params)
    current, face, cons, cards = _inspect(base, mesh, deck, clean)
    if current != prepared:
        raise ValueError("native circular mesh plan is stale")
    if not callable(getattr(mesh, "NumberPerimeters", None)):
        raise NotImplementedError("native NumberPerimeters is unavailable")
    if not callable(getattr(mesh, "CreateCircularMesh", None)):
        raise NotImplementedError("native CreateCircularMesh is unavailable")
    result = mesh.NumberPerimeters(cons, str(clean["edges_per_cons"]), False, False, "edges", False)
    if type(result) is not int or result != 1:
        raise RuntimeError("NumberPerimeters failed to assign the requested boundary segments")
    created = mesh.CreateCircularMesh(
        [face], only_circular=True, only_even=True, radius_tol=clean["radius_tol"],
        pattern="o-grid", only_unmeshed=True,
    )
    returned = getattr(created, "meshed_ents", None)
    return _verify_after(base, mesh, deck, clean, current, face, cons, cards, returned)
