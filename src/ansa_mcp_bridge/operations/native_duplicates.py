"""Controlled, pair-scoped removal of duplicate native FACE entities."""

import math
from collections import Counter

from . import entity_catalog as catalog


_MAX_FACES = 10000
_MAX_CONS = 50000
_MAX_ENTITIES = 100000
_MAX_PAIRS = 100


def _finite(value, label):
    if isinstance(value, bool) or type(value) not in (int, float):
        raise ValueError(f"{label} must be a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return value


def _normalize(params, deck):
    if type(deck) is not int or deck <= 0:
        raise ValueError("deck must be a positive integer")
    if type(params) is not dict or set(params) != {"face_pairs", "tolerance", "similarity", "keep"}:
        raise ValueError("params must contain only face_pairs, tolerance, similarity, and keep")
    raw_pairs = params["face_pairs"]
    if type(raw_pairs) is not list or not raw_pairs or len(raw_pairs) > _MAX_PAIRS:
        raise ValueError(f"face_pairs must contain between 1 and {_MAX_PAIRS} pairs")
    pairs = []
    used_ids = {}
    for index, raw_pair in enumerate(raw_pairs):
        if type(raw_pair) is not list or len(raw_pair) != 2:
            raise ValueError(f"face_pairs[{index}] must contain exactly two FACE IDs")
        ids = []
        for value in raw_pair:
            if type(value) is not int or value <= 0:
                raise ValueError("FACE IDs must be positive integers")
            ids.append(value)
        if ids[0] == ids[1]:
            raise ValueError("a FACE pair must contain two distinct IDs")
        pair = sorted(ids)
        for face_id in pair:
            if face_id in used_ids:
                raise ValueError("face_pairs must be disjoint")
            used_ids[face_id] = index
        pairs.append(pair)
    tolerance = _finite(params["tolerance"], "tolerance")
    similarity = _finite(params["similarity"], "similarity")
    if tolerance <= 0:
        raise ValueError("tolerance must be positive")
    if not 0 <= similarity <= 100:
        raise ValueError("similarity must be between 0 and 100")
    keep = params["keep"]
    if type(keep) is not str or keep not in ("positive", "negative"):
        raise ValueError("keep must be 'positive' or 'negative'")
    return {"face_pairs": pairs, "tolerance": tolerance,
            "similarity": similarity, "keep": keep}


def _collect(base, deck, kind, *, container=None, visible=False, maximum=_MAX_ENTITIES):
    values = base.CollectEntities(
        deck, container, kind, filter_visible=visible
    )
    if type(values) not in (list, tuple) or len(values) > maximum:
        raise RuntimeError(f"CollectEntities({kind}) returned an invalid or oversized collection")
    return list(values)


def _references(base, deck, entities, expected_type=None, label="entity collection"):
    refs = [catalog._entity_reference(base, deck, entity, expected_type) for entity in entities]
    keys = [(ref["type"], ref["id"]) for ref in refs]
    if len(keys) != len(dict.fromkeys(keys)):
        raise RuntimeError(f"{label} contains duplicate entity identities")
    return sorted(refs, key=lambda ref: (ref["type"], ref["id"]))


def _entity_rows(base, deck, *, visible=False):
    entities = _collect(base, deck, "FACE", visible=visible)
    return _references(base, deck, entities, label="all-entity collection"), entities


def _visible_entities(base, deck):
    refs, _entities = _entity_rows(base, deck, visible=True)
    return refs


def _model_state(base, deck):
    elements = _collect(base, deck, "__ELEMENTS__", maximum=_MAX_ENTITIES)
    volumes = _collect(base, deck, "VOLUME", maximum=_MAX_ENTITIES)
    if elements:
        raise ValueError("duplicate FACE removal requires a full model with no finite elements")
    if volumes:
        raise ValueError("duplicate FACE removal requires a model without VOLUME entities")

    faces = _collect(base, deck, "FACE", maximum=_MAX_FACES)
    face_refs = _references(base, deck, faces, "FACE", "FACE collection")
    face_ids = [ref["id"] for ref in face_refs]
    if not face_ids:
        raise ValueError("the model contains no FACE entities")
    face_cons = {}
    cons_faces = {}
    for face in faces:
        face_id = catalog._entity_reference(base, deck, face, "FACE")["id"]
        boundaries = _collect(base, deck, "CONS", container=face, maximum=_MAX_CONS)
        refs = _references(base, deck, boundaries, "CONS", f"FACE {face_id} boundary")
        face_cons[face_id] = [ref["id"] for ref in refs]
        for cons_id in face_cons[face_id]:
            cons_faces.setdefault(cons_id, []).append(face_id)

    cons_entities = _collect(base, deck, "CONS", maximum=_MAX_CONS)
    cons_refs = _references(base, deck, cons_entities, "CONS", "CONS collection")
    cons_ids = [ref["id"] for ref in cons_refs]
    if any(cons_id not in cons_ids for cons_id in cons_faces):
        raise RuntimeError("a FACE boundary CONS is missing from the full model inventory")
    return {
        "element_count": 0,
        "volume_count": 0,
        "face_ids": face_ids,
        "cons_ids": cons_ids,
        "face_cons": [
            {"face_id": face_id, "cons_ids": face_cons[face_id]}
            for face_id in face_ids
        ],
        "cons_faces": [
            {"cons_id": cons_id, "face_ids": sorted(cons_faces.get(cons_id, []))}
            for cons_id in cons_ids
        ],
        "_face_cons": face_cons,
        "_cons_faces": {cons_id: sorted(cons_faces.get(cons_id, [])) for cons_id in cons_ids},
        "_faces": {ref["id"]: entity for ref, entity in zip(face_refs, sorted(
            faces, key=lambda item: catalog._entity_reference(base, deck, item, "FACE")["id"]))},
        "_cons": {ref["id"]: entity for ref, entity in zip(cons_refs, sorted(
            cons_entities, key=lambda item: catalog._entity_reference(base, deck, item, "CONS")["id"]))},
    }


def _public_state(state):
    return {key: state[key] for key in (
        "element_count", "volume_count", "face_ids", "cons_ids", "face_cons", "cons_faces"
    )}


def _geometry(base, face):
    area = _finite(base.GetFaceArea(face), "FACE area")
    center_raw = base.EntityCenter(face)
    bounds_raw = base.BoundBox([face])
    if area <= 0 or type(center_raw) not in (list, tuple) or len(center_raw) != 3:
        raise ValueError("FACE area or center is unavailable")
    if type(bounds_raw) not in (list, tuple) or len(bounds_raw) != 6:
        raise ValueError("FACE bounds are unavailable")
    center = [_finite(value, "FACE center coordinate") for value in center_raw]
    bounds = [_finite(value, "FACE bound") for value in bounds_raw]
    return {"area": area, "center": center, "bounds": bounds}


def _pair_rows(base, deck, clean, state):
    rows = []
    for pair in clean["face_pairs"]:
        first_id, second_id = pair
        if first_id not in state["_faces"] or second_id not in state["_faces"]:
            raise LookupError(f"FACE pair {pair} contains an ID absent from the full model")
        first_cons = state["_face_cons"][first_id]
        second_cons = state["_face_cons"][second_id]
        if not first_cons or first_cons != second_cons:
            raise ValueError(f"FACE pair {pair} does not have the same explicit CONS boundary")
        first = _geometry(base, state["_faces"][first_id])
        second = _geometry(base, state["_faces"][second_id])
        center_distance = math.dist(first["center"], second["center"])
        max_bounds_delta = max(abs(a - b) for a, b in zip(first["bounds"], second["bounds"]))
        area_similarity = min(first["area"], second["area"]) / max(first["area"], second["area"]) * 100.0
        if center_distance > clean["tolerance"] or max_bounds_delta > clean["tolerance"]:
            raise ValueError(f"FACE pair {pair} does not coincide within tolerance")
        if area_similarity + 1e-12 < clean["similarity"]:
            raise ValueError(f"FACE pair {pair} is below the requested area similarity")
        for cons_id in first_cons:
            cons = state["_cons"].get(cons_id)
            adjacent = base.GetFacesOfCons(cons)
            if type(adjacent) not in (list, tuple):
                raise RuntimeError(f"GetFacesOfCons failed for CONS {cons_id}")
            adjacent_ids = [catalog._entity_reference(base, deck, entity, "FACE")["id"]
                            for entity in adjacent]
            if len(adjacent_ids) != len(dict.fromkeys(adjacent_ids)):
                raise RuntimeError(f"CONS {cons_id} has duplicate FACE adjacency")
            if sorted(adjacent_ids) != state["_cons_faces"][cons_id]:
                raise RuntimeError(f"CONS {cons_id} FACE adjacency disagrees with the boundary graph")
            if first_id not in adjacent_ids or second_id not in adjacent_ids:
                raise ValueError(f"CONS {cons_id} is not shared by both FACEs in pair {pair}")
        rows.append({
            "face_ids": pair,
            "boundary_cons_ids": first_cons,
            "face_geometry": [first, second],
            "center_distance": center_distance,
            "max_bounds_delta": max_bounds_delta,
            "area_similarity": area_similarity,
        })
    return rows


def plan(base, mesh, deck, params):
    """Capture read-only, whole-model and pair-specific duplicate evidence."""
    del mesh
    clean = _normalize(params, deck)
    state = _model_state(base, deck)
    pairs = _pair_rows(base, deck, clean, state)
    visible = _visible_entities(base, deck)
    ids = {ref["id"] for ref in visible}
    targets = {i for pair in clean["face_pairs"] for i in pair}
    if not ids - targets and not any(set(pair) <= ids for pair in clean["face_pairs"]):
        raise ValueError("Keep a surviving FACE visible")
    return {
        "ok": True,
        "mode": "plan",
        "read_only": True,
        "usable_for_mutation": False,
        "deck": deck,
        "request": clean,
        "preconditions": {"finite_element_count": 0, "volume_count": 0},
        "model": _public_state(state),
        "pairs": pairs,
        "visible_entities": visible,
        "native_api": "ansa.base.RmdblSameSide",
        "delete_mode": "delete",
        "auxiliary_set_created": False,
    }


def _expect_model(actual, expected, label):
    if _public_state(actual) != expected:
        raise RuntimeError(f"FACE/CONS model state changed unexpectedly {label}")


def _check_removal(before, after, deleted):
    # ANSA can renumber shared CONS when the number of owners changes.
    expected = Counter(tuple(i for i in row["face_ids"] if i != deleted)
                       for row in before["cons_faces"])
    observed = Counter(tuple(row["face_ids"]) for row in after["cons_faces"])
    if expected != observed or after["face_ids"] != [i for i in before["face_ids"] if i != deleted]:
        raise RuntimeError("Unexpected FACE removal or changed CONS incidence")


def _restore_visibility(base, deck, original_refs, deleted_ids):
    remaining = [ref for ref in original_refs if ref["id"] not in deleted_ids]
    if not remaining:
        raise RuntimeError("No surviving visible FACE")
    faces = [catalog._get_entity(base, deck, "FACE", ref["id"])[0] for ref in remaining]
    base.Or(faces)
    actual = _visible_entities(base, deck)
    if actual != remaining:
        raise RuntimeError("FACE visibility restoration failed")
    return actual


def apply(base, mesh, deck, params, prepared_plan):
    """Delete each isolated duplicate pair and verify native FACE/CONS readback."""
    del mesh
    clean = _normalize(params, deck)
    if type(prepared_plan) is not dict or prepared_plan.get("mode") != "plan":
        raise ValueError("a current duplicate FACE plan is required")
    if prepared_plan.get("deck") != deck or prepared_plan.get("request") != clean:
        raise ValueError("duplicate FACE plan does not match deck or request")
    state = _model_state(base, deck)
    _expect_model(state, prepared_plan.get("model"), "before apply")
    pair_rows = _pair_rows(base, deck, clean, state)
    if pair_rows != prepared_plan.get("pairs"):
        raise ValueError("duplicate FACE geometry changed since planning")
    original_visible = _visible_entities(base, deck)
    if original_visible != prepared_plan.get("visible_entities"):
        raise ValueError("visible entity scope changed since planning")

    deleted_ids = []
    mappings = []
    expected = _public_state(state)
    failure = None
    try:
        for pair in clean["face_pairs"]:
            if pair[0] in deleted_ids or pair[1] in deleted_ids:
                raise RuntimeError("a requested FACE was already removed by an earlier pair")
            isolated_state = _model_state(base, deck)
            _expect_model(isolated_state, expected, "before pair isolation")
            entities = [isolated_state["_faces"][face_id] for face_id in pair]
            status = base.Or(entities)
            if type(status) is not int or status != 1:
                raise RuntimeError(f"base.Or failed to isolate FACE pair {pair}: {status!r}")
            isolated = _visible_entities(base, deck)
            expected_isolated = [{"deck": deck, "type": "FACE", "id": face_id} for face_id in pair]
            if isolated != expected_isolated:
                raise RuntimeError(f"FACE pair {pair} was not isolated as the only visible scope")
            result = base.RmdblSameSide(
                clean["tolerance"], clean["similarity"], clean["keep"], "delete"
            )
            if type(result) is not int or result != 1:
                raise RuntimeError(f"RmdblSameSide failed for FACE pair {pair}: {result!r}")

            after_state = _model_state(base, deck)
            before_ids = expected["face_ids"]
            after_ids = after_state["face_ids"]
            removed = [face_id for face_id in pair if face_id in before_ids and face_id not in after_ids]
            kept = [face_id for face_id in pair if face_id in after_ids]
            if len(removed) != 1 or len(kept) != 1:
                raise RuntimeError(f"RmdblSameSide did not remove exactly one FACE from pair {pair}")
            deleted_ids.append(removed[0])
            _check_removal(expected, after_state, removed[0])
            next_expected = _public_state(after_state)
            for cons_id in after_state["_face_cons"][kept[0]]:
                adjacent = base.GetFacesOfCons(after_state["_cons"][cons_id])
                if type(adjacent) not in (list, tuple):
                    raise RuntimeError(f"GetFacesOfCons readback failed for CONS {cons_id}")
                adjacent_ids = [catalog._entity_reference(base, deck, entity, "FACE")["id"]
                                for entity in adjacent]
                graph_ids = next(row["face_ids"] for row in next_expected["cons_faces"]
                                 if row["cons_id"] == cons_id)
                if sorted(adjacent_ids) != graph_ids:
                    raise RuntimeError(f"CONS {cons_id} adjacency changed unexpectedly")
            mappings.append({"face_ids": pair, "kept_face_id": kept[0], "deleted_face_id": removed[0]})
            expected = next_expected
    except Exception as exc:
        failure = exc

    try:
        restored = _restore_visibility(base, deck, original_visible, deleted_ids)
    except Exception as restore_error:
        if failure is not None:
            raise RuntimeError(f"duplicate removal failed ({failure}); visibility restoration failed ({restore_error})") from failure
        raise
    if failure is not None:
        raise failure
    final_state = _model_state(base, deck)
    _expect_model(final_state, expected, "after visibility restoration")
    return {
        "ok": True,
        "mode": "apply",
        "read_only": False,
        "native_api": "ansa.base.RmdblSameSide",
        "delete_mode": "delete",
        "auxiliary_set_created": False,
        "keep": clean["keep"],
        "pairs": mappings,
        "retained_face_ids": [row["kept_face_id"] for row in mappings],
        "deleted_face_ids": deleted_ids,
        "model_after": _public_state(final_state),
        "visibility_restored": True,
        "visible_entities_after": restored,
    }


__all__ = ["plan", "apply"]
