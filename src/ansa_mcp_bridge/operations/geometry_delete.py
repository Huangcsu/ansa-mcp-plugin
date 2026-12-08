"""Guarded deletion of isolated, unmeshed FACE entities on mesh decks."""

from ..deck_adapter import mesh_cards
from . import entity_catalog as catalog
from .geometry import _bounds, _finite_number, _unit_normal
from .inspection import _deck, _id_list, _params, _require_api
from .meshing import _face_snapshot


_MAX_BATCH = 100
_MAX_SCAN = 10000
_MAX_CONS = 1000
_FACE_FIELDS = frozenset({"ID", "PID", "Thickness", "Frozen"})
_GEOMETRY_FIELDS = frozenset({"area", "center", "bounds", "normal"})


def _supported(constants, deck):
    cards = mesh_cards(deck, constants)
    if not cards.model_write_validated:
        raise ValueError("controlled FACE deletion is not validated for this deck")
    return cards


def _protected_types(cards):
    return tuple(dict.fromkeys((
        cards.node_type,
        cards.shell_type,
        cards.solid_type,
        "CURVE",
        "__PROPERTIES__",
        "__MATERIALS__",
        "__CONNECTIONS__",
    )))


def _collection(base, deck, entity_type, containers=None, maximum=_MAX_SCAN):
    entities = _require_api(base, "CollectEntities", "ansa.base.CollectEntities")(
        deck, containers, entity_type)
    if type(entities) not in (list, tuple) or len(entities) > maximum:
        raise RuntimeError(f"{entity_type} collection is invalid or exceeds {maximum} entities")
    references = [catalog._entity_reference(base, deck, entity,
                  None if entity_type.startswith("__") else entity_type) for entity in entities]
    keys = [(ref["type"], ref["id"]) for ref in references]
    if len(set(keys)) != len(keys):
        raise RuntimeError(f"{entity_type} collection contains duplicate identities")
    return list(entities), keys


def _card_scope(base, deck, entity, reference):
    from . import volume_meshing

    label = f"{reference['type']} {reference['id']}"
    labels = volume_meshing._card_fields(entity, deck, label)
    if not labels:
        return {"entity": reference, "card_fields": [], "fields": {}}
    return volume_meshing._read_full_card(
        base, deck, entity, reference, label, omit_derived=True
    )


def _protected_category(base, deck, entity_type):
    entities, keys = _collection(base, deck, entity_type)
    rows = {}
    for entity, (expected_type, entity_id) in zip(entities, keys):
        reference = catalog._entity_reference(
            base,
            deck,
            entity,
            None if entity_type.startswith("__") else expected_type,
            entity_id,
        )
        key = f"{reference['type']}:{reference['id']}"
        if key in rows:
            raise RuntimeError(
                f"{entity_type} protection contains duplicate entity {key}"
            )
        rows[key] = _card_scope(base, deck, entity, reference)
    return rows


def _protected_scope(base, deck, protected_types):
    return {
        entity_type: _protected_category(base, deck, entity_type)
        for entity_type in protected_types
    }


def _geometry(base, face):
    area = _finite_number(_require_api(base, "GetFaceArea", "ansa.base.GetFaceArea")(face), "FACE area")
    if area <= 0:
        raise RuntimeError("controlled FACE deletion requires a positive area")
    raw = _require_api(base, "Cog", "ansa.base.Cog")(face)
    if type(raw) not in (list, tuple) or len(raw) != 3:
        raise RuntimeError("FACE center must contain three finite coordinates")
    return {"area": area, "center": [_finite_number(value, "FACE center") for value in raw],
            "bounds": _bounds(base, [face]), "normal": _unit_normal(base, face)}


def _snapshot(base, mesh, deck, entity_id):
    face, row, shell_ids = _face_snapshot(base, mesh, deck, entity_id)
    if row["fields"]["Frozen"] != "NO":
        raise ValueError("controlled FACE deletion requires an unfrozen FACE")
    if row["macro_face_ids"] != [entity_id] or row["macro"]["id"] != entity_id:
        raise ValueError("controlled FACE deletion requires a single-FACE macro")
    if shell_ids:
        raise ValueError("controlled FACE deletion requires an unmeshed FACE")
    cons, keys = _collection(base, deck, "CONS", face, _MAX_CONS)
    cons_ids = sorted(key[1] for key in keys)
    if not cons_ids:
        raise RuntimeError("FACE boundary CONS could not be confirmed")
    adjacent = _require_api(base, "GetFacesOfCons", "ansa.base.GetFacesOfCons")(cons)
    if type(adjacent) not in (list, tuple):
        raise RuntimeError("GetFacesOfCons returned an invalid FACE collection")
    neighbour_ids = {catalog._entity_reference(base, deck, entity, "FACE")["id"] for entity in adjacent}
    if neighbour_ids != {entity_id}:
        raise ValueError("controlled FACE deletion requires boundary CONS without adjacent FACEs")
    return face, {"id": entity_id, "expected_fields": row["fields"],
                  "expected_geometry": _geometry(base, face), "expected_cons_ids": cons_ids}


def prepare_preview(base, mesh, constants, deck, face_ids):
    """Return fresh conditions for eligible candidates; never delete or select."""
    _supported(constants, deck)
    if len(face_ids) > _MAX_BATCH:
        raise ValueError(f"deletion preconditions may cover at most {_MAX_BATCH} FACEs")
    conditions, rejected = [], []
    for entity_id in face_ids:
        try:
            _face, condition = _snapshot(base, mesh, deck, entity_id)
            conditions.append(condition)
        except Exception as exc:
            rejected.append({"id": entity_id, "error": f"{type(exc).__name__}: {exc}"})
    return {"delete_ready": bool(conditions) and not rejected,
            "delete_conditions": conditions, "delete_rejections": rejected}


def _validate_geometry(value):
    value = _params(value, _GEOMETRY_FIELDS)
    if _finite_number(value["area"], "expected FACE area") <= 0:
        raise ValueError("expected FACE area must be positive")
    for key, size in (("center", 3), ("bounds", 6), ("normal", 3)):
        vector = value[key]
        if type(vector) is not list or len(vector) != size:
            raise ValueError(f"expected {key} must contain {size} finite numbers")
        for item in vector:
            _finite_number(item, "expected " + key)
    return value


def _face_scope(base, deck, face):
    reference = catalog._entity_reference(base, deck, face, "FACE")
    row = _card_scope(base, deck, face, reference)
    row["geometry"] = _geometry(base, face)
    return row


def _scope(base, deck, excluded_faces, boundary_ids, protected_types):
    faces, keys = _collection(base, deck, "FACE")
    outside = {}
    for face, (_, entity_id) in zip(faces, keys):
        if entity_id not in excluded_faces:
            outside[entity_id] = _face_scope(base, deck, face)
    cons, cons_keys = _collection(base, deck, "CONS")
    outside_cons = {}
    for entity, (_, entity_id) in zip(cons, cons_keys):
        if entity_id not in boundary_ids:
            reference = catalog._entity_reference(base, deck, entity, "CONS", entity_id)
            outside_cons[entity_id] = _card_scope(base, deck, entity, reference)
    protected = _protected_scope(base, deck, protected_types)
    return {
        "face_ids": {key[1] for key in keys},
        "outside": outside,
        "cons_ids": {key[1] for key in cons_keys},
        "outside_cons": outside_cons,
        "protected_types": list(protected_types),
        "protected": protected,
    }


def _scope_changes(before, after):
    before_keys, after_keys = set(before), set(after)
    return {
        "removed": sorted(before_keys - after_keys),
        "added": sorted(after_keys - before_keys),
        "changed": sorted(
            key for key in before_keys & after_keys
            if not catalog._strict_equal(before[key], after[key])
        ),
    }


def _protective_readback(base, deck, before, result):
    errors = []
    changed_types, unconfirmed_types = set(), []
    changed_keys, added_keys, removed_keys = set(), set(), set()
    for entity_type in before["protected_types"]:
        try:
            after = _protected_category(base, deck, entity_type)
            changes = _scope_changes(before["protected"][entity_type], after)
            for bucket, target in (
                ("changed", changed_keys),
                ("added", added_keys),
                ("removed", removed_keys),
            ):
                for key in changes[bucket]:
                    target.add(key)
                    row = (after if bucket == "added" else before["protected"][entity_type]).get(key)
                    changed_types.add(
                        row["entity"]["type"] if row is not None
                        else key.split(":", 1)[0]
                    )
            if any(changes.values()):
                errors.append(
                    f"{entity_type} card, connectivity or identity changed"
                )
        except Exception as exc:
            unconfirmed_types.append(entity_type)
            errors.append(
                f"{entity_type} protected readback: {type(exc).__name__}: {exc}"
            )
    result.update({
        "changed_protected_types": sorted(changed_types),
        "changed_protected_entity_count": len(changed_keys),
        "changed_protected_entities": sorted(changed_keys)[:100],
        "added_protected_entity_count": len(added_keys),
        "added_protected_entities": sorted(added_keys)[:100],
        "removed_protected_entity_count": len(removed_keys),
        "removed_protected_entities": sorted(removed_keys)[:100],
        "unconfirmed_protected_types": unconfirmed_types,
    })
    return errors


def _readback(base, deck, requested, boundary_ids, before, result):
    """Persist each independent observation before attempting later API reads."""
    errors = []
    try:
        faces, keys = _collection(base, deck, "FACE")
        after_ids = {key[1] for key in keys}
        removed, added = before["face_ids"] - after_ids, after_ids - before["face_ids"]
        result.update({"face_count_after": len(after_ids), "deleted_face_ids": sorted(removed & requested),
                       "remaining_requested_face_ids": sorted(requested & after_ids),
                       "outside_removed_face_count": len(removed - requested),
                       "outside_removed_face_ids": sorted(removed - requested)[:100],
                       "unexpected_added_face_count": len(added), "unexpected_added_face_ids": sorted(added)[:100]})
        if removed != requested or added:
            errors.append("FACE deletion was partial or changed FACE identities outside the requested IDs")
        changed, unconfirmed, details = [], [], []
        for face, (_, entity_id) in zip(faces, keys):
            if entity_id in requested or entity_id not in before["outside"]:
                continue
            try:
                actual = _face_scope(base, deck, face)
                if not catalog._strict_equal(actual, before["outside"][entity_id]):
                    changed.append(entity_id)
            except Exception as exc:
                unconfirmed.append(entity_id)
                if len(details) < 8:
                    details.append(f"FACE {entity_id}: {type(exc).__name__}: {exc}")
        result.update({"changed_outside_face_count": len(changed), "changed_outside_face_ids": sorted(changed)[:100],
                       "unconfirmed_outside_face_count": len(unconfirmed),
                       "unconfirmed_outside_face_ids": sorted(unconfirmed)[:100]})
        if changed:
            errors.append("geometry or card fields changed on outside FACEs")
        if unconfirmed:
            errors.append("outside FACE readback incomplete: " + "; ".join(details))
    except Exception as exc:
        errors.append(f"FACE identity readback: {type(exc).__name__}: {exc}")
    try:
        cons, keys = _collection(base, deck, "CONS")
        after_cons = {key[1] for key in keys}
        removed_cons, added_cons = before["cons_ids"] - after_cons, after_cons - before["cons_ids"]
        removed_boundary = removed_cons & boundary_ids
        remaining_boundary = boundary_ids & after_cons
        result.update({
            "removed_boundary_cons_count": len(removed_boundary),
            "remaining_boundary_cons_count": len(remaining_boundary),
            "remaining_boundary_cons_ids": sorted(remaining_boundary)[:100],
            "outside_removed_cons_count": len(removed_cons - boundary_ids),
            "unexpected_added_cons_count": len(added_cons),
        })
        if removed_cons - boundary_ids or added_cons:
            errors.append("CONS identities changed outside the requested FACE boundary scope")
        if remaining_boundary:
            errors.append("requested FACE boundary CONS remain after deletion")
        changed_cons, unconfirmed_cons, details = [], [], []
        cons_by_id = {key[1]: entity for entity, key in zip(cons, keys)}
        for entity_id, expected in before["outside_cons"].items():
            try:
                actual = _card_scope(
                    base, deck, cons_by_id[entity_id],
                    catalog._entity_reference(base, deck, cons_by_id[entity_id], "CONS", entity_id),
                )
                if not catalog._strict_equal(actual, expected):
                    changed_cons.append(entity_id)
            except Exception as exc:
                unconfirmed_cons.append(entity_id)
                if len(details) < 8:
                    details.append(f"CONS {entity_id}: {type(exc).__name__}: {exc}")
        result.update({
            "changed_outside_cons_count": len(changed_cons),
            "changed_outside_cons_ids": sorted(changed_cons)[:100],
            "unconfirmed_outside_cons_count": len(unconfirmed_cons),
            "unconfirmed_outside_cons_ids": sorted(unconfirmed_cons)[:100],
        })
        if changed_cons:
            errors.append("card fields changed on outside CONS")
        if unconfirmed_cons:
            errors.append("outside CONS readback incomplete: " + "; ".join(details))
    except Exception as exc:
        errors.append(f"CONS readback: {type(exc).__name__}: {exc}")
    errors.extend(_protective_readback(base, deck, before, result))
    if result["changed_protected_entity_count"] or result["added_protected_entity_count"] or result["removed_protected_entity_count"]:
        errors.append(
            "protected node, element, curve, property, material or connection definitions changed"
        )
    result["scope_verified"] = not errors
    return errors


def _delete(base, mesh, constants, deck, params):
    cards = _supported(constants, deck)
    protected_types = _protected_types(cards)
    items = params["faces"]
    if type(items) is not list or not 1 <= len(items) <= _MAX_BATCH:
        raise ValueError(f"faces must contain 1 to {_MAX_BATCH} complete preconditions")
    ids = _id_list([item.get("id") if type(item) is dict else None for item in items], "faces.id", _MAX_BATCH)
    requested = set(ids)
    validated, boundary_ids = [], set()
    # Complete all validation and scope readback before the first possible write.
    for item in items:
        item = _params(item, ("id", "expected_fields", "expected_geometry", "expected_cons_ids"))
        if type(item["expected_fields"]) is not dict or set(item["expected_fields"]) != _FACE_FIELDS:
            raise ValueError("expected_fields must contain exactly ID, PID, Thickness and Frozen")
        expected_geometry = _validate_geometry(item["expected_geometry"])
        expected_cons = sorted(_id_list(item["expected_cons_ids"], "expected_cons_ids", _MAX_CONS))
        catalog._validate_entity_values(base, deck, "FACE", item["id"], item["expected_fields"])
        face, actual = _snapshot(base, mesh, deck, item["id"])
        if not catalog._strict_equal(actual["expected_geometry"], expected_geometry):
            raise RuntimeError(f"FACE {item['id']} geometry changed since it was read")
        if actual["expected_cons_ids"] != expected_cons:
            raise RuntimeError(f"FACE {item['id']} boundary CONS changed since they were read")
        validated.append(face)
        boundary_ids.update(expected_cons)
    before = _scope(base, deck, requested, boundary_ids, protected_types)
    delete = _require_api(base, "DeleteEntity", "ansa.base.DeleteEntity")
    result = {"deck": deck, "requested_face_ids": sorted(requested), "scope_verified": False,
              "force": False, "compress": False, "face_count_before": len(before["face_ids"]),
              "protected_types": list(protected_types)}
    errors = []
    try:
        result["return_code"] = delete(validated, force=False, compress=False)
    except Exception as exc:
        errors.append(f"DeleteEntity: {type(exc).__name__}: {exc}")
    errors.extend(_readback(base, deck, requested, boundary_ids, before, result))
    if errors:
        result.update({"ok": False, "error": "; ".join(errors), "possible_effects": True})
    elif result.get("return_code") != 0:
        result["warnings"] = ["DeleteEntity returned a nonzero status; exact scope was confirmed by independent readback"]
    return result


def execute(state, tool, params):
    state.assert_main()
    from ansa import base, constants, mesh
    if tool != "geometry_delete":
        raise ValueError("unsupported geometry deletion operation")
    params = _params(params, ("deck", "faces"))
    return _delete(base, mesh, constants, _deck(base, params), params)
