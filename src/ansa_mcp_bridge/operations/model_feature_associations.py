"""数据库 Feature 的有界只读关联与范围证据，不更新原生特征。"""

from ..deck_adapter import mesh_cards
from . import entity_catalog as catalog, geometry_features as geometry
from . import (
    model_features as reads,
    structured_evidence as evidence,
    volume_meshing as volume,
)


_KINDS = frozenset({"FILLET", "CHAMFER", "HOLE 2D"})
_MAX_FEATURES = 200
_MAX_MEMBERS = 5000
_MAX_BYTES = 8 * 1024 * 1024
REPORT_KIND = "model_feature_associations"


def _key(reference):
    return reference["type"], reference["id"]


def capture(state, base, deck, part_ids, feature_types=None):
    """每次从原生数据库重取，不缓存实体句柄或实例化 CONS 周界 GRID。"""
    shell_type = mesh_cards(deck).shell_type
    context = evidence._context(state, deck)
    errors = {}
    try:
        context = geometry._context(state, base, deck)
    except Exception as exc:
        errors["context"] = reads._error(exc)
    parts = [
        catalog._get_entity(base, deck, "ANSAPART", part_id)
        for part_id in sorted(part_ids)
    ]
    part_rows, inventory = reads._inventory(
        base,
        deck,
        parts,
        base.FeatureHandler([part for part, _ in parts]),
    )
    selected = [
        entry
        for entry in inventory
        if feature_types is None or entry[1]["type"] in feature_types
    ]
    if len(selected) > _MAX_FEATURES:
        raise ValueError(
            "association snapshot exceeds 200 selected Features; "
            "narrow Part/type scope"
        )
    material, details, faces = [], {}, set()
    members_count = total_bytes = 0
    for part_id, reference, entity in selected:
        key = (part_id, *_key(reference))
        row = {
            "contents": None,
            "face_ids": None,
            "cons_ids": None,
            "contents_status": "unsupported",
            "evidence_status": "unsupported",
            "validity": "unknown",
            "errors": {},
            "source": {
                "kind": "database_feature",
                "ownership_method": (
                    "FeatureHandler.get_features_of_part(part)"
                ),
                "card_method": "card_fields + GetEntityCardValues",
                "contents_method": (
                    "CollectEntities(feature, __ALL_ENTITIES__)"
                ),
                "face_method": (
                    "native FACE members and GetFacesOfCons(CONS)"
                ),
            },
        }
        full_card = None
        if reference["type"] not in _KINDS:
            row["errors"]["contents"] = (
                "Feature category is outside the verified CAD association contract"
            )
        else:
            try:
                labels = catalog._entity_card_labels(entity, deck)
                full_card = reads._card(base, deck, entity, labels)
                if full_card["errors"]:
                    row["errors"]["card"] = (
                        "Full Feature card is not completely readable"
                    )
                members = volume._collect(
                    base,
                    deck,
                    "__ALL_ENTITIES__",
                    container=entity,
                )
                members_count += len(members)
                if members_count > _MAX_MEMBERS:
                    raise OverflowError(
                        "association snapshot exceeds 5000 member references"
                    )
                row["contents"] = sorted(
                    [ref for _, ref in members],
                    key=_key,
                )
                row["contents_status"] = "ok" if members else "empty"
                if any(
                    ref["type"] not in {"FACE", "CONS", "HOT POINT", shell_type}
                    for _, ref in members
                ):
                    row["evidence_status"] = "unsupported"
                    row["errors"]["geometry"] = (
                        "Only CAD FACE/CONS/HOT POINT and verified attached "
                        "SHELL contents are supported"
                    )
                else:
                    if any(ref["type"] == shell_type for _, ref in members):
                        row["attached_fe"] = reads._attached_shells(
                            base,
                            deck,
                            part_id,
                            members,
                            _MAX_MEMBERS,
                        )
                        row["cad_contents"] = [
                            ref
                            for ref in row["contents"]
                            if ref["type"] != shell_type
                        ]
                    face_ids = {
                        ref["id"]
                        for _, ref in members
                        if ref["type"] == "FACE"
                    }
                    cons_ids = {
                        ref["id"]
                        for _, ref in members
                        if ref["type"] == "CONS"
                    }
                    for member, ref in members:
                        if ref["type"] != "CONS":
                            continue
                        adjacent = base.GetFacesOfCons(member)
                        if type(adjacent) not in (list, tuple) or not adjacent:
                            raise RuntimeError(
                                "CONS FACE adjacency is unreadable or empty"
                            )
                        face_ids.update(
                            catalog._entity_reference(
                                base,
                                deck,
                                face,
                                "FACE",
                            )["id"]
                            for face in adjacent
                        )
                    row.update(
                        face_ids=sorted(face_ids),
                        cons_ids=sorted(cons_ids),
                    )
                    faces.update(face_ids)
                    row["evidence_status"] = (
                        "partial" if row["errors"] or not face_ids else "ok"
                    )
            except OverflowError:
                raise
            except Exception as exc:
                row["errors"]["contents"] = reads._error(exc)
                row["evidence_status"] = (
                    "partial"
                    if row["contents"] is not None
                    else "unreadable"
                )
                if row["contents"] is None:
                    row["contents_status"] = "unreadable"
        if catalog._entity_reference(base, deck, entity) != reference:
            raise RuntimeError(
                "Feature identity changed while reading associations"
            )
        record = {
            "part_id": part_id,
            "entity": reference,
            "card": full_card,
            "association": row,
        }
        total_bytes += len(evidence._encoded(record))
        if total_bytes > _MAX_BYTES:
            raise ValueError(
                "association snapshot exceeds 8 MiB detail budget"
            )
        material.append(record)
        details[key] = row

    witness = None
    if faces:
        try:
            # Reuses scoped CAD export, FACE/CONS topology and HOT POINT positions.
            # No CONS->GRID collection: that native query can instantiate nodes.
            witness, _ = geometry._witness(
                state,
                base,
                deck,
                {"face_ids": sorted(faces), "curve_ids": []},
                {"scoped_export_calls": 0},
                face_limit=100,
                all_active_decks=True,
            )
        except Exception as exc:
            errors["geometry"] = reads._error(exc)
    for row in details.values():
        if row["evidence_status"] != "ok":
            continue
        if witness is None:
            row["evidence_status"] = "partial"
            continue
        covered_points = {
            point["id"]
            for point in witness["vertices"]
        }
        covered_cons = {
            edge["id"]
            for edge in witness["boundaries"]
        }
        uncovered_member = any(
            ref["type"] == "HOT POINT"
            and ref["id"] not in covered_points
            for ref in row["contents"]
        )
        if uncovered_member or not set(row["cons_ids"]) <= covered_cons:
            row["evidence_status"] = "partial"
            row["errors"]["geometry"] = (
                "Direct members are not fully covered by the CAD FACE "
                "boundary witness"
            )
        else:
            row["validity"] = "current"
            row["face_parts"] = [
                part
                for part in witness["parts"]
                if part["id"] in row["face_ids"]
            ]
            row["geometry_snapshot_sha256"] = witness[
                "source_snapshot_sha256"
            ]
    if len(evidence._encoded(material)) > _MAX_BYTES:
        raise ValueError(
            "association snapshot exceeds 8 MiB final detail budget"
        )
    # Detect context/inventory changes during native reads, without trusting epoch.
    again_parts, again = reads._inventory(
        base,
        deck,
        parts,
        base.FeatureHandler([part for part, _ in parts]),
    )
    inventory_refs = [
        (part_id, reference)
        for part_id, reference, _ in inventory
    ]
    if (again_parts != part_rows
            or [(part_id, reference) for part_id, reference, _ in again]
            != inventory_refs):
        raise RuntimeError(
            "Feature inventory changed while reading associations; "
            "obtain a fresh query"
        )
    if (not errors.get("context")
            and geometry._context(state, base, deck) != context):
        raise RuntimeError(
            "model context changed while reading associations"
        )
    inventory_complete = all(
        part["query_status"] == "ok" and not part["errors"]
        for part in part_rows
    )
    if errors or not inventory_complete:
        status = "partial" if details or inventory_complete else "unreadable"
    elif not details:
        status = "empty"
    elif all(row["evidence_status"] == "ok" for row in details.values()):
        status = "ok"
    elif len({row["evidence_status"] for row in details.values()}) == 1:
        status = next(iter(details.values()))["evidence_status"]
    else:
        status = "partial"
    if status not in {"ok", "empty"}:
        for row in details.values():
            row["validity"] = "unknown"
    fingerprint = geometry._hash({
        "context": context,
        "parts": part_rows,
        "inventory": inventory_refs,
        "features": material,
        "geometry": witness,
    })
    return {
        "details": details,
        "snapshot_sha256": fingerprint,
        "context": context,
        "evidence_status": status,
        "validity": "current" if status in {"ok", "empty"} else "unknown",
        "errors": errors,
        "geometry_snapshot_sha256": (
            witness["source_snapshot_sha256"] if witness else None
        ),
        "cad_export_sha256": (
            witness["cad_export_sha256"] if witness else None
        ),
        "scope": {
            "part_ids": sorted(part_ids),
            "feature_types": (
                sorted(feature_types) if feature_types else None
            ),
            "face_ids": sorted(faces),
            "meaning": (
                "Part inventory and selected Feature cards/contents plus "
                "related CAD FACE topology/export"
            ),
        },
    }


def enrich(state, base, result, params):
    snapshot = capture(
        state,
        base,
        result["deck"],
        params["part_ids"],
        params.get("feature_types"),
    )
    expected = params.get("expected_snapshot_sha256")
    stale = expected not in (None, snapshot["snapshot_sha256"])
    status = "stale" if stale else snapshot["evidence_status"]
    validity = "stale" if stale else snapshot["validity"]
    if not result["complete"] and status in {"ok", "empty"}:
        status = "partial"
    for row in result["features"]:
        detail = snapshot["details"][
            (row["part_id"], *_key(row["entity"]))
        ]
        row.update({
            key: value
            for key, value in detail.items()
            if key != "errors"
        })
        row["association_errors"] = detail["errors"]
        if stale:
            row.update(evidence_status="stale", validity="stale")
        row["model_revision"] = snapshot["snapshot_sha256"]
    result.update(
        include_contents=True,
        evidence_status=status,
        validity=validity,
        snapshot_sha256=snapshot["snapshot_sha256"],
        expected_snapshot_sha256=expected,
        snapshot_matches_expected=(
            not stale if expected is not None else None
        ),
        model_revision={
            "context": snapshot["context"],
            "scope": snapshot["scope"],
            "snapshot_sha256": snapshot["snapshot_sha256"],
        },
        geometry_snapshot_sha256=snapshot["geometry_snapshot_sha256"],
        cad_export_sha256=snapshot["cad_export_sha256"],
        units={
            "length": snapshot["context"].get("units"),
            "angle": "degree",
            "coordinates": "ANSA model coordinates",
        },
        source={
            "kind": "database_features",
            "recognition_parameters": None,
            "recognition_parameters_status": (
                "unknown; historical settings are not inferred from current defaults"
            ),
            "recognition_validity": (
                "unknown; current association evidence does not revalidate "
                "recognition accuracy"
            ),
        },
        lifecycle_request={
            "part_ids": sorted(params["part_ids"]),
            "feature_types": params.get("feature_types"),
        },
        lifecycle_errors=snapshot["errors"],
        pagination_consistency=(
            "snapshot digest covers selected inventory/details, independent "
            "of fields/offset/limit; compare digest between queries"
        ),
        freshness=(
            "re-read scoped CAD export/topology and Feature "
            "inventory/cards/contents; export precision only; no permanent "
            "entity identity"
        ),
    )
    result["complete"] = (
        result["complete"] and status in {"ok", "empty"}
    )
    return result


def validate_report(state, base, deck, result):
    request = result["lifecycle_request"]
    try:
        fresh = capture(
            state,
            base,
            deck,
            request["part_ids"],
            request.get("feature_types"),
        )
    except Exception as exc:
        raise ValueError(
            "stale or unreadable Feature association evidence; re-query: "
            + reads._error(exc)
        ) from exc
    if fresh["snapshot_sha256"] != result["snapshot_sha256"]:
        raise ValueError(
            "stale Feature association evidence; obtain fresh "
            "model_features_list(include_contents=True)"
        )


__all__ = ["enrich", "validate_report"]
