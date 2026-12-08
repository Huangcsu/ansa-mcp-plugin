"""Controlled removal of solid mesh from explicit native Map Block volumes.

The write uses ``mesh.VolumesErase`` after a bounded full-model preflight.  A
second deletion is reserved for nodes that survive the native volume erase and
are independently proven to have no remaining element or engineering use.
"""

from collections import Counter
import copy

from . import cad_map, geometry_features as features, inspection
from . import map_block_inspection, meshing_context, part_aggregates
from . import structured_native as native, volume_meshing as guards


_PARAMS = ("deck", "volume_ids")
_MAX_VOLUMES = 20
_MAX_MODEL_ENTITIES = 10000
_MAX_SELECTED_SOLIDS = 5000
_MAX_GROUP_GRIDS = 10000
_MAX_REFERENCE_ENTRIES = 20000
_MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
_COUNT_FIELDS = (
    "Hexas",
    "Pentas",
    "Tetras",
    "Pyramids",
    "Polyhedrals",
    "Grids",
    "Internal grids",
)
_VOLUME_MUTABLE_FIELDS = frozenset({
    "state",
    "status",
    "order",
    *_COUNT_FIELDS,
    "lastedit",
})
_PART_MUTABLE_FIELDS = frozenset({
    *part_aggregates.MASS_FIELDS,
    "Last Edit",
})
_SOLID_PROPERTY_MUTABLE_FIELDS = frozenset({"numelem"})
_FREEZE_FIELDS = ("FROZEN", "FROZEN_DELETE", "FROZEN_ID")


def normalize(params, applying=False):
    """Validate and canonicalize the bridge operation arguments."""
    extra = ("expected_plan_sha256", "backup_path") if applying else ()
    inspection._params(params, _PARAMS + extra)
    clean = {
        "deck": native._positive_int(params["deck"], "deck"),
        "volume_ids": sorted(
            native._id_list(params["volume_ids"], "volume_ids", _MAX_VOLUMES)
        ),
    }
    if applying:
        clean["expected_plan_sha256"] = native._validate_digest(
            params["expected_plan_sha256"], "expected_plan_sha256"
        )
        backup_path = params["backup_path"]
        if type(backup_path) is not str or not backup_path:
            raise ValueError("backup_path must be a non-empty path string")
        clean["backup_path"] = backup_path
    return clean


def _field_key(name):
    return "".join(character.casefold() for character in str(name) if character.isalnum())


def _field_name(row, name):
    target = _field_key(name)
    labels = row.get("card_fields")
    fields = row.get("fields")
    if type(labels) not in (list, tuple) or type(fields) is not dict:
        raise RuntimeError("entity card fields are unavailable")
    matches = [
        actual
        for actual in labels
        if type(actual) is str and _field_key(actual) == target
    ]
    if len(matches) != 1 or matches[0] not in fields:
        raise RuntimeError(f"required raw card field is unavailable: {name}")
    return matches[0]


def _field_value(row, name):
    return row["fields"][_field_name(row, name)]


def _optional_field_value(row, name):
    target = _field_key(name)
    labels = row.get("card_fields")
    fields = row.get("fields")
    if type(labels) not in (list, tuple) or type(fields) is not dict:
        raise RuntimeError("entity card fields are unavailable")
    matches = [
        actual
        for actual in labels
        if type(actual) is str and _field_key(actual) == target
    ]
    if len(matches) > 1:
        raise RuntimeError(f"ambiguous raw card field: {name}")
    if not matches or matches[0] not in fields:
        return None
    return fields[matches[0]]


def _count(value, label):
    try:
        return native._volume_count(value)
    except ValueError as exc:
        raise ValueError(f"{label} is not a non-negative integer") from exc


def _entity_key(entity, deck, label):
    ident = getattr(entity, "_id", None)
    method = getattr(entity, "ansa_type", None)
    if type(ident) is not int or ident <= 0 or not callable(method):
        raise RuntimeError(f"{label} is not a valid native entity")
    kind = method(deck)
    if type(kind) is not str or not kind:
        raise RuntimeError(f"{label} has no valid native entity type")
    return kind, ident


def _reference_groups(base, deck, entities, label):
    """Return a complete sorted reference map for the explicit entities."""
    entities = list(entities)
    if not entities:
        return {}
    requested = {}
    ordered = []
    for entity in entities:
        key = _entity_key(entity, deck, label)
        if key in requested:
            raise RuntimeError(f"{label} contains duplicate entity identity: {key}")
        requested[key] = entity
        ordered.append(entity)
    returned = base.ReferenceEntities(ordered, group_results=True, deck=deck)
    if type(returned) is not dict:
        raise RuntimeError(f"{label} reference map was not returned")
    result = {}
    total = 0
    for source, references in returned.items():
        key = _entity_key(source, deck, label + " source")
        if key in result or key not in requested:
            raise RuntimeError(f"{label} reference map contains an unexpected source")
        if type(references) not in (list, tuple):
            raise RuntimeError(f"{label} references for {key} are not a complete list")
        total += len(references)
        if total > _MAX_REFERENCE_ENTRIES:
            raise ValueError(f"{label} exceeds the reference evidence budget")
        rows = []
        seen = set()
        for reference in references:
            value = _entity_key(reference, deck, label + " reference")
            if value in seen:
                raise RuntimeError(f"{label} references contain a duplicate entity")
            seen.add(value)
            rows.append(value)
        result[key] = tuple(sorted(rows))
    if set(result) != set(requested):
        raise RuntimeError(f"{label} reference map is incomplete")
    return result


def _element_groups(base, deck, nodes, label):
    """Return complete element attachments for explicit node entities."""
    node_kind = native._node_kind(deck)
    nodes = list(nodes)
    if not nodes:
        return {}
    requested = {}
    ordered = []
    for node in nodes:
        key = _entity_key(node, deck, label)
        if key[0] != node_kind:
            raise RuntimeError(f"{label} contains a non-{node_kind} entity")
        if key in requested:
            raise RuntimeError(f"{label} contains duplicate {node_kind} identity")
        requested[key] = node
        ordered.append(node)
    returned = base.NodesToElements(ordered, sources=["entities"])
    if type(returned) is not dict:
        raise RuntimeError(f"{label} element map was not returned")
    result = {}
    total = 0
    for source, attachments in returned.items():
        key = _entity_key(source, deck, label + " source")
        if key in result or key not in requested:
            raise RuntimeError(
                f"{label} element map contains an unexpected {node_kind}"
            )
        if type(attachments) not in (list, tuple):
            raise RuntimeError(f"{label} element attachments are not a complete list")
        total += len(attachments)
        if total > _MAX_REFERENCE_ENTRIES:
            raise ValueError(f"{label} exceeds the element evidence budget")
        rows = []
        seen = set()
        for attachment in attachments:
            value = _entity_key(attachment, deck, label + " attachment")
            if value in seen:
                raise RuntimeError(f"{label} element attachments contain a duplicate")
            seen.add(value)
            rows.append(value)
        result[key] = tuple(sorted(rows))
    if set(result) != set(requested):
        raise RuntimeError(f"{label} element map is incomplete")
    return result


def _collection(base, deck, kind):
    return {
        reference["id"]: entity
        for entity, reference in guards._collect(base, deck, kind)
    }


def _serialized_reference_map(values):
    return {
        f"{kind}:{ident}": [[reference_kind, reference_id] for reference_kind, reference_id in rows]
        for (kind, ident), rows in sorted(values.items())
    }


def _surface_by_volume(block):
    element_by_id = {
        row["id"]: row for row in block["surface_mesh"]["elements"]
    }
    node_by_id = {
        row["id"]: row for row in block["surface_mesh"]["nodes"]
    }
    result = {}
    for volume in block["volumes"]:
        shell_ids = volume["surface_shell_ids"]
        missing = sorted(set(shell_ids) - set(element_by_id))
        if missing:
            raise RuntimeError("Map Block surface SHELL inventory is incomplete")
        node_ids = {
            node_id
            for shell_id in shell_ids
            for node_id in element_by_id[shell_id]["nodes"]
        }
        missing_nodes = sorted(node_ids - set(node_by_id))
        if missing_nodes:
            raise RuntimeError("Map Block surface GRID inventory is incomplete")
        result[volume["volume_id"]] = {
            "boundary_shell_ids": sorted(shell_ids),
            "boundary_grid_ids": sorted(node_ids),
        }
    return result


def _element_owner(row, selected_volume_ids):
    block_id = row.get("block_id")
    if type(block_id) is not str or not block_id.startswith("VOLUME:"):
        raise ValueError("every selected SOLID must have one readable VOLUME owner")
    try:
        volume_id = int(block_id.split(":", 1)[1])
    except (TypeError, ValueError) as exc:
        raise RuntimeError("native SOLID VOLUME ownership is malformed") from exc
    if volume_id not in selected_volume_ids:
        raise ValueError("selected SOLID ownership is outside the explicit VOLUME group")
    return volume_id


def _mesh_membership(
    mesh_snapshot,
    block,
    selected_volume_ids,
    before_rows,
):
    if (
        mesh_snapshot.get("complete") is not True
        or type(mesh_snapshot.get("elements")) is not list
        or type(mesh_snapshot.get("nodes")) is not list
    ):
        raise ValueError("complete selected SOLID/GRID capture is unavailable")
    ownership = mesh_snapshot.get("ownership")
    if (
        type(ownership) is not dict
        or ownership.get("complete") is not True
        or ownership.get("origin") != "native_VOLUME_membership"
    ):
        raise ValueError("complete native VOLUME/SOLID ownership is unavailable")
    if len(mesh_snapshot["elements"]) > _MAX_SELECTED_SOLIDS:
        raise ValueError("selected Map Block group exceeds the 5000-SOLID budget")
    nodes = {}
    for node in mesh_snapshot["nodes"]:
        ident = native._positive_int(node.get("id"), "captured GRID ID")
        if ident in nodes:
            raise RuntimeError("selected SOLID capture contains duplicate GRIDs")
        nodes[ident] = node
    if len(nodes) > _MAX_GROUP_GRIDS:
        raise ValueError("selected Map Block group exceeds the 10000-GRID budget")
    solids_by_volume = {ident: [] for ident in selected_volume_ids}
    nodes_by_volume = {ident: set() for ident in selected_volume_ids}
    properties_by_volume = {ident: set() for ident in selected_volume_ids}
    all_solids = []
    for row in mesh_snapshot["elements"]:
        ident = native._positive_int(row.get("id"), "captured SOLID ID")
        volume_id = _element_owner(row, selected_volume_ids)
        node_ids = row.get("nodes")
        if (
            type(node_ids) is not list
            or not node_ids
            or any(type(node_id) is not int or node_id <= 0 for node_id in node_ids)
            or len(node_ids) != len(set(node_ids))
            or not set(node_ids).issubset(nodes)
        ):
            raise RuntimeError(f"SOLID {ident} has invalid or missing GRID references")
        solids_by_volume[volume_id].append(ident)
        nodes_by_volume[volume_id].update(node_ids)
        properties_by_volume[volume_id].add(
            native._positive_int(row.get("property_id"), f"SOLID {ident} property ID")
        )
        all_solids.append(ident)
    if len(all_solids) != len(set(all_solids)):
        raise RuntimeError("selected SOLID capture contains duplicate identities")
    surface = _surface_by_volume(block)
    result = {}
    for volume in block["volumes"]:
        volume_id = volume["volume_id"]
        volume_row = before_rows.get(("VOLUME", volume_id))
        if volume_row is None:
            raise ValueError(f"VOLUME {volume_id} is missing from the model snapshot")
        expected = volume_row.get("solid_ids")
        if type(expected) is not list or sorted(expected) != sorted(solids_by_volume[volume_id]):
            raise ValueError(f"VOLUME {volume_id} membership differs from its SOLID capture")
        boundary_nodes = set(surface[volume_id]["boundary_grid_ids"])
        used_nodes = nodes_by_volume[volume_id]
        if not boundary_nodes.issubset(used_nodes):
            raise RuntimeError(f"VOLUME {volume_id} boundary GRID is absent from its SOLID mesh")
        internal_nodes = used_nodes - boundary_nodes
        fields = volume["card"]["fields"]
        type_counts = Counter(row["type"] for row in mesh_snapshot["elements"]
                              if _element_owner(row, selected_volume_ids) == volume_id)
        expected_counts = {
            "Hexas": type_counts.get("CHEXA", 0),
            "Pentas": type_counts.get("CPENTA", 0),
            "Tetras": 0,
            "Pyramids": 0,
            "Polyhedrals": 0,
            "Grids": len(used_nodes),
            "Internal grids": len(internal_nodes),
        }
        for name, value in expected_counts.items():
            if _count(fields.get(name), f"VOLUME {volume_id} {name}") != value:
                raise ValueError(
                    f"VOLUME {volume_id} {name} count differs from its SOLID capture"
                )
        result[volume_id] = {
            "solid_ids": sorted(solids_by_volume[volume_id]),
            "node_ids": sorted(used_nodes),
            "boundary_shell_ids": surface[volume_id]["boundary_shell_ids"],
            "boundary_grid_ids": sorted(boundary_nodes),
            "internal_grid_ids": sorted(internal_nodes),
            "property_ids": sorted(properties_by_volume[volume_id]),
            "element_type_counts": dict(sorted(type_counts.items())),
        }
    return {
        "solid_by_id": {
            row["id"]: row for row in mesh_snapshot["elements"]
        },
        "grid_by_id": nodes,
        "by_volume": result,
        "solid_ids": sorted(all_solids),
    }


def _solid_card_freeze_state(row, solid_id):
    values = {
        name: _optional_field_value(row, name)
        for name in _FREEZE_FIELDS
    }
    if any(type(value) is str and value.casefold() == "yes" for value in values.values()):
        raise ValueError(f"selected SOLID {solid_id} is frozen")
    if all(type(value) is str and value.casefold() == "no" for value in values.values()):
        return "explicit_unfrozen", values
    return "unknown", values


def _frozen_checks(base, deck, block, before_rows, mesh_membership):
    solid_kind = native._solid_kind(deck)
    node_kind = native._node_kind(deck)
    explicit_unfrozen_ids = []
    direct_read_ids = []
    direct_reads = []
    for ident in mesh_membership["solid_ids"]:
        row = before_rows.get((solid_kind, ident))
        if row is None:
            raise ValueError(f"selected SOLID {ident} is missing from the model snapshot")
        state, _values = _solid_card_freeze_state(row, ident)
        if state == "explicit_unfrozen":
            explicit_unfrozen_ids.append(ident)
        else:
            entity = features._entity(base, deck, solid_kind, ident)
            values = base.GetEntityCardValues(deck, entity, _FREEZE_FIELDS)
            if type(values) is not dict or set(values) != set(_FREEZE_FIELDS):
                raise ValueError(
                    f"selected SOLID {ident} freeze fields are incomplete"
                )
            if any(
                type(value) is str and value.casefold() == "yes"
                for value in values.values()
            ):
                raise ValueError(f"selected SOLID {ident} is frozen")
            if not all(
                type(value) is str and value.casefold() == "no"
                for value in values.values()
            ):
                raise ValueError(
                    f"selected SOLID {ident} has an unknown frozen state"
                )
            direct_read_ids.append(ident)
            direct_reads.append({
                "solid_id": ident,
                "FROZEN": values["FROZEN"],
                "FROZEN_DELETE": values["FROZEN_DELETE"],
                "FROZEN_ID": values["FROZEN_ID"],
            })
    part_ids = {volume["part_id"] for volume in block["volumes"]}
    for part_id in part_ids:
        row = before_rows.get(("ANSAPART", part_id))
        if row is None:
            raise ValueError(f"selected VOLUME Part {part_id} is absent from the model snapshot")
        if _optional_field_value(row, "Freeze") != "NO":
            raise ValueError(f"selected Part {part_id} must be explicitly unfrozen")
        if _optional_field_value(row, "Is Group") != "NO":
            raise ValueError(f"selected Part {part_id} must not be a group")
    for volume in block["volumes"]:
        for face_id in volume["face_ids"]:
            row = before_rows.get(("FACE", face_id))
            if row is None:
                raise ValueError(f"Map Block boundary FACE {face_id} is missing")
            if _optional_field_value(row, "Frozen") != "NO":
                raise ValueError(f"Map Block boundary FACE {face_id} must be explicitly unfrozen")
    cons_ids = {
        row["id"] for row in block["cad_witness"]["boundaries"]
    }
    for cons_id in sorted(cons_ids):
        row = before_rows.get(("CONS", cons_id))
        if row is None:
            raise ValueError(f"Map Block boundary CONS {cons_id} is missing")
        value = _optional_field_value(row, "Frozen")
        if value not in (None, "NO"):
            raise ValueError(f"Map Block boundary CONS {cons_id} is frozen")
    for ident in mesh_membership["grid_by_id"]:
        raw = before_rows.get((node_kind, ident))
        if raw is None:
            raise ValueError(f"Map Block {node_kind} {ident} is missing")
        _freeze_state_from_row(raw, f"Map Block {node_kind} {ident}")
    return {
        "card_explicit_unfrozen_solid_ids": explicit_unfrozen_ids,
        "direct_read_unfrozen_solid_ids": direct_read_ids,
        "direct_read_api": "ansa.base.GetEntityCardValues",
        "direct_reads": direct_reads,
        "remaining_unknown_solid_ids": [],
    }


def _freeze_state_from_row(row, label):
    for name, value in row["fields"].items():
        if _field_key(name) not in {"frozen", "frozenid", "frozendelete"}:
            continue
        if type(value) is str and value.casefold() == "yes":
            raise ValueError(f"{label} is frozen")


def _classification(
    block,
    membership,
    solid_references,
    node_references,
    node_elements,
    deck,
):
    solid_kind = native._solid_kind(deck)
    node_kind = native._node_kind(deck)
    solid_property_kind = native._solid_property_kind(deck)
    selected_volumes = {volume["volume_id"] for volume in block["volumes"]}
    selected_parts = {volume["part_id"] for volume in block["volumes"]}
    selected_solids = {
        (solid_kind, ident) for ident in membership["solid_ids"]
    }
    selected_properties = {
        (solid_property_kind, property_id)
        for row in membership["by_volume"].values()
        for property_id in row["property_ids"]
    }
    allowed_solid_references = (
        {("VOLUME", ident) for ident in selected_volumes}
        | {("ANSAPART", ident) for ident in selected_parts}
        | selected_properties
    )
    for key, references in solid_references.items():
        unexpected = sorted(set(references) - allowed_solid_references)
        if unexpected:
            raise ValueError(
                f"{key[0]} {key[1]} has an engineering/reference use: {unexpected[:8]}"
            )

    boundary_grid_ids = {
        ident
        for row in membership["by_volume"].values()
        for ident in row["boundary_grid_ids"]
    }
    group_grid_ids = {
        (node_kind, ident) for ident in membership["grid_by_id"]
    }
    if set(node_references) != group_grid_ids or set(node_elements) != group_grid_ids:
        raise RuntimeError("selected SOLID GRID reference maps are incomplete")

    internal_grid_ids = set()
    protected_grid_ids = set()
    allowed_structural = (
        selected_solids
        | {("ANSAPART", ident) for ident in selected_parts}
        | selected_properties
    )
    for key in sorted(group_grid_ids):
        ident = key[1]
        attachments = set(node_elements[key])
        references = set(node_references[key])
        if not selected_solids.intersection(attachments):
            raise RuntimeError(f"GRID {ident} is not attached to any selected SOLID")
        if ident in boundary_grid_ids:
            protected_grid_ids.add(ident)
            continue
        outside_elements = attachments - selected_solids
        if outside_elements:
            raise ValueError(
                f"internal GRID {ident} has ambiguous outside-FE ownership: "
                f"{sorted(outside_elements)[:8]}"
            )
        engineering = references - allowed_structural
        if engineering:
            raise ValueError(
                f"internal GRID {ident} has an engineering/reference use: "
                f"{sorted(engineering)[:8]}"
            )
        internal_grid_ids.add(ident)

    planned_internal = {
        ident
        for row in membership["by_volume"].values()
        for ident in row["internal_grid_ids"]
    }
    if internal_grid_ids != planned_internal:
        raise RuntimeError("native internal GRID classification differs from card counts")
    return {
        "boundary_grid_ids": sorted(boundary_grid_ids),
        "internal_grid_ids": sorted(internal_grid_ids),
        "protected_grid_ids": sorted(protected_grid_ids),
        "solid_reference_sha256": features._hash(
            _serialized_reference_map(solid_references)
        ),
        "node_reference_sha256": features._hash(
            _serialized_reference_map(node_references)
        ),
        "node_element_sha256": features._hash(
            _serialized_reference_map(node_elements)
        ),
    }


def _require_native(base, mesh):
    for name in (
        "CalcElementMass",
        "CurrentDeck",
        "DataBaseName",
        "DeleteEntity",
        "GetLengthUnits",
        "NodesToElements",
        "ReferenceEntities",
    ):
        if not callable(getattr(base, name, None)):
            raise NotImplementedError("required native API unavailable: " + name)
    for name in ("VolumesErase", "GetVolumeBoundary", "GetMapVolumeBoundaries"):
        if not callable(getattr(mesh, name, None)):
            raise NotImplementedError("required native API unavailable: " + name)


def preflight(state, base, mesh, constants, params):
    """Capture and bind all state required for one controlled Map Block rework."""
    state.assert_main()
    clean = normalize({key: params[key] for key in _PARAMS})
    deck = inspection._deck(base, clean)
    native._check_structured_deck(constants, deck)
    _require_native(base, mesh)
    if base.CurrentDeck() != deck:
        raise ValueError("requested deck must be active")

    node_kind = native._node_kind(deck)
    shell_kind = native._shell_kind(deck)
    solid_kind = native._solid_kind(deck)
    solid_property_kind = native._solid_property_kind(deck)
    entity_types = {
        "node": node_kind,
        "shell": shell_kind,
        "solid": solid_kind,
        "solid_property": solid_property_kind,
    }
    context = guards._execution_context(state, deck)
    model_context = features._context(state, base, deck)
    if model_context.get("units") != "millimeter":
        raise ValueError("Map Block rework requires a millimeter model")
    database = model_context.get("database")
    if type(database) is not str or not database:
        raise ValueError("Map Block rework requires an existing saved model")
    from pathlib import Path
    if not Path(database).is_file():
        raise ValueError("Map Block rework requires an existing saved model")

    block = map_block_inspection.capture(
        state, base, mesh, constants, deck, clean["volume_ids"]
    )
    if len({volume["part_id"] for volume in block["volumes"]}) != 1:
        raise ValueError("explicit Map Block volume_ids must belong to one Part")
    selected_volumes = set(clean["volume_ids"])
    if {volume["volume_id"] for volume in block["volumes"]} != selected_volumes:
        raise RuntimeError("native Map Block volume inventory differs from the request")

    before = cad_map._snapshot(state, base, deck)
    if len(before.get("entities", ())) > _MAX_MODEL_ENTITIES:
        raise ValueError("model exceeds the 10000-entity protection budget")
    if len(guards._encoded(before)) > _MAX_SNAPSHOT_BYTES:
        raise ValueError("model snapshot exceeds the 8 MiB protection budget")
    before_rows = native._scope_map(before)
    boundary_shell_ids = {
        ident
        for volume in block["volumes"]
        for ident in volume["surface_shell_ids"]
    }
    typed_boundary_shell_ids = {
        ident
        for (kind, ident) in before_rows
        if kind == shell_kind
    }
    missing_boundary_shells = sorted(
        boundary_shell_ids - typed_boundary_shell_ids
    )
    if missing_boundary_shells:
        raise RuntimeError(
            "Map Block surface does not contain the deck-native shell type: "
            + str(missing_boundary_shells[:8])
        )

    for volume in block["volumes"]:
        volume_id = volume["volume_id"]
        row = before_rows.get(("VOLUME", volume_id))
        if row is None:
            raise ValueError(f"Map Block VOLUME {volume_id} is missing from the snapshot")
        fields = volume["card"]["fields"]
        if (
            fields.get("Type") != "Map Block"
            or fields.get("State") != "Meshed"
            or fields.get("Status") != "Meshed"
            or fields.get("Order") != "1st"
            or fields.get("Frozen") != "NO"
        ):
            raise ValueError(
                f"VOLUME {volume_id} must be a Meshed first-order Map Block and unfrozen"
            )
        if volume.get("caps_match_complete_boundary") is not True:
            raise ValueError(f"VOLUME {volume_id} has incomplete Map Block caps")
        if volume.get("face_mesh_membership_complete") is not True:
            raise ValueError(f"VOLUME {volume_id} has incomplete FACE/SHELL membership")
        solid_ids = row.get("solid_ids")
        if type(solid_ids) is not list or not solid_ids:
            raise ValueError(f"VOLUME {volume_id} has no supported SOLID mesh to erase")
        if native._positive_int(fields.get("PID"), f"VOLUME {volume_id} PID") <= 0:
            raise ValueError(
                f"VOLUME {volume_id} has no valid {solid_property_kind}"
            )
        if before_rows.get((solid_property_kind, fields["PID"])) is None:
            raise ValueError(
                f"VOLUME {volume_id} {solid_property_kind} is absent from the snapshot"
            )

    selected_solids = sorted({
        ident
        for volume in block["volumes"]
        for ident in before_rows[("VOLUME", volume["volume_id"])]["solid_ids"]
    })
    if len(selected_solids) != sum(
        len(before_rows[("VOLUME", volume["volume_id"])]["solid_ids"])
        for volume in block["volumes"]
    ):
        raise ValueError("a selected SOLID belongs to multiple explicit VOLUMEs")
    mesh_snapshot = native.capture_mesh(
        base,
        constants,
        deck,
        selected_solids,
        allow_structured_decks=True,
    )
    membership = _mesh_membership(
        mesh_snapshot, block, selected_volumes, before_rows
    )
    for volume in block["volumes"]:
        volume_id = volume["volume_id"]
        if (
            sorted(membership["by_volume"][volume_id]["solid_ids"])
            != sorted(before_rows[("VOLUME", volume_id)]["solid_ids"])
        ):
            raise RuntimeError(f"VOLUME {volume_id} membership changed during preflight")

    all_solids = _collection(base, deck, solid_kind)
    if not set(membership["solid_ids"]).issubset(all_solids):
        raise RuntimeError("selected SOLID inventory differs from the model inventory")
    frozen_evidence = _frozen_checks(
        base, deck, block, before_rows, membership
    )

    grid_entities = _collection(base, deck, node_kind)
    missing_grids = sorted(set(membership["grid_by_id"]) - set(grid_entities))
    if missing_grids:
        raise RuntimeError(f"selected SOLID GRIDs are missing: {missing_grids[:8]}")
    node_elements = _element_groups(
        base,
        deck,
        [grid_entities[ident] for ident in sorted(membership["grid_by_id"])],
        "selected SOLID GRIDs",
    )
    node_references = _reference_groups(
        base,
        deck,
        [grid_entities[ident] for ident in sorted(membership["grid_by_id"])],
        "selected SOLID GRIDs",
    )
    solid_references = _reference_groups(
        base,
        deck,
        [all_solids[ident] for ident in membership["solid_ids"]],
        "selected SOLIDs",
    )
    classification = _classification(
        block,
        membership,
        solid_references,
        node_references,
        node_elements,
        deck,
    )

    settings = meshing_context.capture(state, base, mesh)
    guards._same_context(state, deck, context)
    if features._context(state, base, deck) != model_context:
        raise RuntimeError("model context changed during Map Block rework preflight")

    body = {
        "params": clean,
        "context": context,
        "model_context": model_context,
        "scope_sha256": features._hash(before),
        "map_block_sha256": block["source_snapshot_sha256"],
        "solid_capture_sha256": mesh_snapshot["snapshot_sha256"],
        "meshing_context_sha256": settings["snapshot_sha256"],
        "entity_types": entity_types,
        "frozen_evidence": frozen_evidence,
        "classification": classification,
        "volume_solid_counts": {
            volume_id: len(membership["by_volume"][volume_id]["solid_ids"])
            for volume_id in clean["volume_ids"]
        },
    }
    return {
        "clean": clean,
        "context": context,
        "model_context": model_context,
        "before": before,
        "block": block,
        "mesh_snapshot": mesh_snapshot,
        "membership": membership,
        "classification": classification,
        "frozen_evidence": frozen_evidence,
        "settings": settings,
        "entity_types": entity_types,
        "part_id": block["volumes"][0]["part_id"],
        "plan_sha256": features._hash(body),
    }


def public_plan(prepared):
    """Return a bounded, non-authorizing description of the pending rework."""
    clean = prepared["clean"]
    volumes = []
    for row in prepared["block"]["volumes"]:
        member = prepared["membership"]["by_volume"][row["volume_id"]]
        volumes.append({
            "volume_id": row["volume_id"],
            "part_id": row["part_id"],
            "property_ids": member["property_ids"],
            "native_state": row["card"]["fields"].get("State"),
            "native_status": row["card"]["fields"].get("Status"),
            "solid_count": len(member["solid_ids"]),
            "grid_count": len(member["node_ids"]),
            "boundary_grid_count": len(member["boundary_grid_ids"]),
            "internal_grid_count": len(member["internal_grid_ids"]),
            "element_types": member["element_type_counts"],
            "caps": row["caps"],
            "face_ids": row["face_ids"],
        })
    return {
        "status": "planned",
        "params": clean,
        "deck": clean["deck"],
        "entity_types": prepared["entity_types"],
        "volume_ids": clean["volume_ids"],
        "plan_sha256": prepared["plan_sha256"],
        "scope_sha256": features._hash(prepared["before"]),
        "map_block_sha256": prepared["block"]["source_snapshot_sha256"],
        "solid_capture_sha256": prepared["mesh_snapshot"]["snapshot_sha256"],
        "meshing_context_sha256": prepared["settings"]["snapshot_sha256"],
        "freeze_evidence": prepared["frozen_evidence"],
        "volumes": volumes,
        "removals": {
            "solid_count": len(prepared["membership"]["solid_ids"]),
            "internal_grid_count": len(
                prepared["classification"]["internal_grid_ids"]
            ),
            "boundary_grid_count": len(
                prepared["classification"]["boundary_grid_ids"]
            ),
            "solid_ids_sha256": features._hash(
                prepared["membership"]["solid_ids"]
            ),
            "internal_grid_ids_sha256": features._hash(
                prepared["classification"]["internal_grid_ids"]
            ),
        },
        "native_call": {
            "api": "ansa.mesh.VolumesErase",
            "arguments": ["explicit selected VOLUME references"],
            "expected_return": 1,
        },
        "residual_grid_cleanup": {
            "api": "ansa.base.DeleteEntity",
            "force": False,
            "compress": False,
            "condition": "only preclassified internal GRIDs with no remaining reference",
        },
        "caps_modified": False,
        "seeds_modified": False,
        "usable_for_mutation": False,
        "expected_native_ready_to_mesh": True,
        "expected_ready_for_fill_preflight": True,
        "public_fill_contract_verified": False,
    }


def validate_report(state, base, mesh, constants, deck, result):
    """Reject stale plan evidence before structured-evidence paging."""
    params = result.get("params")
    if (
        type(params) is not dict
        or params.get("deck") != deck
        or type(params.get("volume_ids")) is not list
    ):
        raise ValueError("Map Block rework plan evidence is malformed")
    current = preflight(state, base, mesh, constants, {
        "deck": params["deck"],
        "volume_ids": params["volume_ids"],
    })
    if current["plan_sha256"] != result.get("plan_sha256"):
        raise ValueError("Map Block rework plan evidence is stale")


def _without_fields(row, names, *, drop_solid_ids=False):
    result = copy.deepcopy(row)
    fields = result.get("fields")
    if type(fields) is not dict:
        raise RuntimeError("entity card fields are unavailable during readback")
    targets = {_field_key(name) for name in names}
    result["fields"] = {
        name: value for name, value in fields.items()
        if _field_key(name) not in targets
    }
    if drop_solid_ids:
        result.pop("solid_ids", None)
    return result


def _grid_rows(snapshot):
    result = {}
    for row in snapshot.get("grids", ()):
        ident = native._positive_int(row.get("id"), "snapshot GRID ID")
        if ident in result:
            raise RuntimeError("snapshot contains duplicate GRID summaries")
        result[ident] = row
    return result


def _solid_property(row):
    property_id = native._positive_int(_optional_field_value(row, "PID"), "SOLID PID")
    return property_id


def _scope_reduction_audit(
    before,
    after,
    prepared,
    *,
    allow_residual_internal_grids=False,
):
    deck = prepared["clean"]["deck"]
    node_kind = native._node_kind(deck)
    solid_kind = native._solid_kind(deck)
    solid_property_kind = native._solid_property_kind(deck)
    old = native._scope_map(before)
    new = native._scope_map(after)
    selected_solids = {
        (solid_kind, ident) for ident in prepared["membership"]["solid_ids"]
    }
    internal_grids = {
        (node_kind, ident)
        for ident in prepared["classification"]["internal_grid_ids"]
    }
    selected_volumes = {
        ("VOLUME", ident) for ident in prepared["clean"]["volume_ids"]
    }
    selected_part = ("ANSAPART", prepared["part_id"])
    selected_properties = {
        (solid_property_kind, _solid_property(row))
        for (kind, _ident), row in old.items()
        if kind == solid_kind and (solid_kind, _ident) in selected_solids
    }

    removed = set(old) - set(new)
    added = set(new) - set(old)
    if added:
        raise RuntimeError("Map Block rework added an unexpected entity")
    allowed_removed = selected_solids | internal_grids
    if removed - allowed_removed:
        raise RuntimeError(
            "Map Block rework removed an out-of-scope entity: "
            + str(sorted(removed - allowed_removed)[:8])
        )
    if selected_solids - removed:
        raise RuntimeError("Map Block rework did not remove every selected SOLID")
    remaining_internal = {
        key for key in internal_grids if key in new
    }
    if remaining_internal and not allow_residual_internal_grids:
        raise RuntimeError("Map Block rework retained internal orphan GRIDs")

    before_grids = _grid_rows(before)
    after_grids = _grid_rows(after)
    if set(after_grids) - set(before_grids):
        raise RuntimeError("Map Block rework added an unexpected GRID")
    removed_grid_ids = set(before_grids) - set(after_grids)
    if removed_grid_ids - {
        ident for _kind, ident in internal_grids
    }:
        raise RuntimeError("Map Block rework removed an out-of-scope GRID")
    for ident, row in before_grids.items():
        if ident in after_grids and after_grids[ident] != row:
            raise RuntimeError(f"Map Block rework changed protected GRID {ident}")

    for name in ("deck", "cad_sha256", "perimeters"):
        if before.get(name) != after.get(name):
            raise RuntimeError(f"Map Block rework changed protected snapshot {name}")
    for name in before:
        if name in {"entities", "grids"}:
            continue
        if before[name] != after.get(name):
            raise RuntimeError(f"Map Block rework changed protected snapshot section {name}")

    for key, old_row in old.items():
        if key not in new:
            continue
        new_row = new[key]
        if key == selected_part:
            old_value = _without_fields(old_row, _PART_MUTABLE_FIELDS)
            new_value = _without_fields(new_row, _PART_MUTABLE_FIELDS)
        elif key in selected_properties:
            old_value = _without_fields(
                old_row, _SOLID_PROPERTY_MUTABLE_FIELDS
            )
            new_value = _without_fields(
                new_row, _SOLID_PROPERTY_MUTABLE_FIELDS
            )
        elif key in selected_volumes:
            old_value = _without_fields(
                old_row, _VOLUME_MUTABLE_FIELDS, drop_solid_ids=True
            )
            new_value = _without_fields(
                new_row, _VOLUME_MUTABLE_FIELDS, drop_solid_ids=True
            )
        else:
            old_value, new_value = old_row, new_row
        if old_value != new_value:
            raise RuntimeError(f"Map Block rework changed protected entity: {key}")

    solid_counts = Counter()
    for (kind, _ident), row in new.items():
        if kind == solid_kind:
            solid_counts[_solid_property(row)] += 1
    for key in selected_properties:
        property_id = key[1]
        row = new.get(key)
        if row is None:
            raise RuntimeError(f"selected PSOLID {property_id} was removed")
        observed = _count(_field_value(row, "Num. Elem"), f"PSOLID {property_id} Num.Elem")
        if observed != solid_counts.get(property_id, 0):
            raise RuntimeError(
                f"PSOLID {property_id} element count differs from remaining SOLID inventory"
            )

    return {
        "removed_solid_ids": sorted(
            ident for kind, ident in removed if kind == solid_kind
        ),
        "removed_grid_ids": sorted(removed_grid_ids),
        "remaining_internal_grid_ids": sorted(
            ident for _kind, ident in remaining_internal
        ),
        "selected_part": selected_part,
        "selected_properties": sorted(selected_properties),
        "after_rows": new,
    }


def _assert_volume_readback(before_block, after_block, after_rows):
    before_ids = [row["volume_id"] for row in before_block["volumes"]]
    after_ids = [row["volume_id"] for row in after_block["volumes"]]
    if after_ids != before_ids:
        raise RuntimeError("Map Block VOLUME identity set changed")
    for name in ("face_membership", "surface_mesh", "cad_witness"):
        if before_block[name] != after_block[name]:
            raise RuntimeError(f"Map Block rework changed protected {name}")
    before_by_id = {
        row["volume_id"]: row for row in before_block["volumes"]
    }
    after_by_id = {
        row["volume_id"]: row for row in after_block["volumes"]
    }
    volumes = []
    for ident in before_ids:
        old, new = before_by_id[ident], after_by_id[ident]
        for name in ("part_id", "face_ids", "caps", "surface_shell_ids"):
            if old[name] != new[name]:
                raise RuntimeError(f"VOLUME {ident} changed protected {name}")
        fields = new["card"]["fields"]
        if (
            new.get("caps_match_complete_boundary") is not True
            or new.get("face_mesh_membership_complete") is not True
            or new.get("native_mapping_status") != "native_ready"
            or fields.get("Type") != "Map Block"
            or fields.get("State") != "Ready to Mesh"
            or fields.get("Status") != "Unmeshed"
            or fields.get("Order") != ""
            or fields.get("Frozen") != "NO"
        ):
            raise RuntimeError(
                f"VOLUME {ident} did not return to native-ready, unmeshed, unfrozen state"
            )
        scope_row = after_rows.get(("VOLUME", ident))
        if scope_row is None:
            raise RuntimeError(f"VOLUME {ident} is missing from the after snapshot")
        if scope_row.get("solid_ids") != []:
            raise RuntimeError(f"VOLUME {ident} still owns SOLID elements")
        for name in _COUNT_FIELDS:
            if _count(fields.get(name), f"VOLUME {ident} {name}") != 0:
                raise RuntimeError(f"VOLUME {ident} {name} did not return to zero")
        volumes.append({
            "volume_id": ident,
            "state": fields.get("State"),
            "status": fields.get("Status"),
            "order": fields.get("Order"),
            "frozen": fields.get("Frozen"),
            "solid_count": 0,
        })
    return volumes


def _cleanup_residual_nodes(state, base, deck, prepared, residual_ids):
    if not residual_ids:
        return {"called": False, "native_return": None, "removed_ids": []}
    state.assert_main()
    guards._same_context(state, deck, prepared["context"])
    current = cad_map._snapshot(state, base, deck)
    current_rows = native._scope_map(current)
    node_kind = native._node_kind(deck)
    planned = set(prepared["classification"]["internal_grid_ids"])
    unexpected = sorted(set(residual_ids) - planned)
    if unexpected:
        raise RuntimeError("residual GRID cleanup contains an unplanned node")
    present = sorted(
        ident for ident in residual_ids
        if (node_kind, ident) in current_rows
    )
    if not present:
        return {"called": False, "native_return": None, "removed_ids": []}
    nodes = [
        features._entity(base, deck, node_kind, ident)
        for ident in present
    ]
    elements = _element_groups(base, deck, nodes, "residual internal GRIDs")
    references = _reference_groups(base, deck, nodes, "residual internal GRIDs")
    for (kind, ident) in sorted(elements):
        if kind != node_kind:
            raise RuntimeError(
                "residual node cleanup received an inconsistent key"
            )
        if elements[(kind, ident)] or references[(kind, ident)]:
            raise RuntimeError(
                f"residual GRID {ident} gained a reference and will not be deleted"
            )
    returned = base.DeleteEntity(nodes, force=False, compress=False)
    return {
        "called": True,
        "native_return": returned,
        "removed_ids": present,
    }


def readback(state, base, mesh, constants, prepared, *, cleanup_orphans=True):
    """Independently prove the rework scope and prepare a bounded receipt."""
    deck = prepared["clean"]["deck"]
    guards._same_context(state, deck, prepared["context"])
    after = cad_map._snapshot(state, base, deck)
    audit = _scope_reduction_audit(
        prepared["before"],
        after,
        prepared,
        allow_residual_internal_grids=True,
    )
    residual = audit["remaining_internal_grid_ids"]
    cleanup = {"called": False, "native_return": None, "removed_ids": []}
    if residual:
        if not cleanup_orphans:
            raise RuntimeError("internal orphan GRIDs remain after native volume erase")
        cleanup = _cleanup_residual_nodes(
            state, base, deck, prepared, residual
        )
        after = cad_map._snapshot(state, base, deck)
        audit = _scope_reduction_audit(
            prepared["before"], after, prepared, allow_residual_internal_grids=False
        )
    if not residual:
        audit = _scope_reduction_audit(
            prepared["before"], after, prepared, allow_residual_internal_grids=False
        )

    after_block = map_block_inspection.capture(
        state, base, mesh, constants, deck, prepared["clean"]["volume_ids"]
    )
    volume_states = _assert_volume_readback(
        prepared["block"], after_block, audit["after_rows"]
    )
    after_settings = meshing_context.capture(state, base, mesh)
    if after_settings["snapshot_sha256"] != prepared["settings"]["snapshot_sha256"]:
        raise RuntimeError("Map Block rework changed mesh parameters, quality or F11 settings")

    before_grids = set(prepared["membership"]["grid_by_id"])
    after_rows = audit["after_rows"]
    node_kind = native._node_kind(deck)
    missing_boundary = sorted(
        ident
        for ident in prepared["classification"]["boundary_grid_ids"]
        if (node_kind, ident) not in after_rows
    )
    if missing_boundary:
        raise RuntimeError("Map Block rework removed a protected boundary/common GRID")

    part_id = prepared["part_id"]
    part_row = after_rows.get(("ANSAPART", part_id))
    if part_row is None:
        raise RuntimeError("Map Block rework removed the selected Part")
    part = features._entity(base, deck, "ANSAPART", part_id)
    aggregate = part_aggregates.capture(base, deck, part, part_row)
    guards._same_context(state, deck, prepared["context"])
    return {
        "ok": True,
        "entity_types": prepared["entity_types"],
        "scope_verified": True,
        "cad_verified": True,
        "public_boundary_verified": True,
        "out_of_group_fe_verified": True,
        "settings_verified": True,
        "native_ready_to_mesh": True,
        "ready_for_fill_preflight": True,
        "public_fill_contract_verified": False,
        "caps_modified": False,
        "seeds_modified": False,
        "solid_mesh_removed": True,
        "removed_solid_ids": audit["removed_solid_ids"],
        "removed_node_ids": audit["removed_grid_ids"],
        "removed_node_count": len(audit["removed_grid_ids"]),
        "removed_grid_ids": audit["removed_grid_ids"],
        "removed_grid_count": len(audit["removed_grid_ids"]),
        "removed_solid_count": len(audit["removed_solid_ids"]),
        "protected_boundary_grid_count": len(
            prepared["classification"]["boundary_grid_ids"]
        ),
        "boundary_grid_ids_preserved": not missing_boundary,
        "preexisting_grid_count": len(before_grids),
        "volume_states": volume_states,
        "orphan_grid_cleanup": cleanup,
        "after_scope_sha256": features._hash(after),
        "native_part_aggregate": aggregate,
    }


def apply_prepared(state, base, mesh, constants, params, prepared):
    """Apply one checked plan using native volume-mesh erase only."""
    clean = normalize(params, applying=True)
    result = {
        "ok": False,
        "status": "failed",
        "scope_verified": False,
        "api_called": False,
        "possible_effects": False,
        "recovery_required": False,
        "plan_sha256": prepared.get("plan_sha256"),
        "volume_ids": clean["volume_ids"],
        "native_api": "ansa.mesh.VolumesErase",
        "native_return": None,
        "caps_modified": False,
        "seeds_modified": False,
        "errors": [],
        "warnings": [],
    }
    plan_params = {key: clean[key] for key in _PARAMS}
    if (
        clean["expected_plan_sha256"] != prepared.get("plan_sha256")
        or plan_params != prepared.get("clean")
    ):
        result.update(
            status="stale",
            error="Map Block rework plan or parameters changed",
        )
        result["errors"].append(result["error"])
        return result

    try:
        backup_args = native._backup_preflight(base, clean)
        result["backup_attempted"] = True
        result["backup"] = native._verify_backup(
            base, constants, *backup_args
        )
        result["backup_verified"] = True
        refreshed = preflight(state, base, mesh, constants, plan_params)
        if refreshed["plan_sha256"] != prepared["plan_sha256"]:
            result.update(
                status="stale",
                error="model, references or settings changed after backup",
            )
            result["errors"].append(result["error"])
            return result
        prepared = refreshed
    except Exception as exc:
        result["error"] = "backup or post-backup preflight: " + native._error_text(exc)
        result["errors"].append(result["error"])
        result.setdefault(
            "backup", native._unconfirmed_backup(clean["backup_path"])
        )
        return result

    volumes = [
        features._entity(base, clean["deck"], "VOLUME", ident)
        for ident in clean["volume_ids"]
    ]
    result["api_called"] = True
    result["possible_effects"] = True
    native_error = None
    try:
        guards._same_context(state, clean["deck"], prepared["context"])
        returned = mesh.VolumesErase(volumes)
        result["native_return"] = (
            returned if type(returned) is int else repr(returned)
        )
        result["native_return_type"] = type(returned).__name__
        if type(returned) is not int or returned != 1:
            result["warnings"].append(
                "VolumesErase did not return the documented success value 1; "
                "the final state is determined by independent readback"
            )
    except Exception as exc:
        native_error = native._error_text(exc)
        result["errors"].append("native VolumesErase: " + native_error)

    if native_error is None:
        try:
            observed = readback(
                state, base, mesh, constants, prepared, cleanup_orphans=True
            )
            result.update(observed)
            cleanup_result = observed.get("orphan_grid_cleanup", {})
            if (
                cleanup_result.get("called") is True
                and cleanup_result.get("native_return") != 0
            ):
                result["warnings"].append(
                    "DeleteEntity did not return 0 for residual internal GRIDs; "
                    "independent absence and scope readback succeeded"
                )
            result.update(
                ok=True,
                status="succeeded",
                possible_effects=False,
                recovery_required=False,
                error=None,
            )
        except Exception as exc:
            result.update(
                status="unknown",
                scope_verified=False,
                possible_effects=True,
                recovery_required=True,
                error="post-erase verification: " + native._error_text(exc),
            )
            result["errors"].append(result["error"])
    else:
        result.update(
            status="unknown",
            scope_verified=False,
            possible_effects=True,
            recovery_required=True,
            error=native_error,
        )
        try:
            observed = readback(
                state, base, mesh, constants, prepared, cleanup_orphans=False
            )
            result["observed_after_exception"] = observed
        except Exception as observation_error:
            result["observation_error"] = native._error_text(observation_error)

    result["errors"] = [
        str(item)[:2048] for item in result.get("errors", [])[:16]
    ]
    result["warnings"] = [
        str(item)[:2048] for item in result.get("warnings", [])[:16]
    ]
    return result


__all__ = [
    "apply_prepared",
    "normalize",
    "preflight",
    "public_plan",
    "readback",
    "validate_report",
]
