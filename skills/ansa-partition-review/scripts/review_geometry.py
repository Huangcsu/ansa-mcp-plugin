"""Load and validate one partition-review revision for plotting."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from ansa_mcp_plugin.cad_partition_worker import interfaces as shared_interfaces
from ansa_mcp_plugin.cad_partition_worker import read_step, solid_rows

_LIMIT = {"plan": 1 << 20, "receipt": 16 << 20, "geometry": 512 << 20}
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_EXTERNAL_RECEIPT_CONTRACT = "ansa.partition_review.step_receipt.v1"


def _map(value, label):
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping")
    return dict(value)


def _arr(value, label, minimum=0, maximum=None):
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"{label} list is too short")
    if maximum is not None and len(value) > maximum:
        raise ValueError(f"{label} list is too long")
    return value


def _need(value, key, label):
    if key not in value:
        raise ValueError(f"{label}.{key} is required")
    return value[key]


def _text(value, label, maximum):
    if type(value) is not str or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f"{label} is invalid text")
    return value.strip()


def _int(value, label, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _num(value, label, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be numeric")
    value = float(value)
    if not math.isfinite(value) or positive and value <= 0:
        raise ValueError(f"{label} must be finite")
    return 0.0 if value == 0 else value


def _vec(value, label, normalize=True):
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"{label} needs 3 numbers")
    result = tuple(_num(item, label) for item in value)
    length = math.hypot(*result)
    if normalize:
        if not math.isfinite(length) or length == 0:
            raise ValueError(f"{label} must have a finite nonzero length")
        return tuple(0.0 if item == 0 else item / length for item in result)
    return result


def _sha(value, label):
    if type(value) is not str or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256")
    return value


def _sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file(value, label, base, limit):
    value = str(value) if isinstance(value, Path) else _text(value, label, 4096)
    path = Path(value)
    path = path if path.is_absolute() else base / path
    try:
        path = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{label} must name an existing file") from exc
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"{label} must be a bounded file")
    return path


def _parse_plan(plan):
    revision = _int(_need(plan, "plan_revision", "plan"), "plan_revision")
    blocks, cad_ids = {}, set()
    for index, item in enumerate(_arr(_need(plan, "blocks", "plan"), "blocks", 1, 128)):
        row = _map(item, f"blocks[{index}]")
        block_id = _text(_need(row, "block_id", "block"), "block_id", 64)
        cad_id = _int(_need(row, "cad_block_id", "block"), "cad_block_id")
        if block_id in blocks or cad_id in cad_ids:
            raise ValueError("block IDs must be unique")
        cad_ids.add(cad_id)
        sweep = row.get("sweep_direction")
        label = _text(_need(row, "label", "block"), "block label", 80)
        blocks[block_id] = {
            "cad_block_id": cad_id,
            "label": label,
            "sweep_direction": None if sweep is None else _vec(sweep, "direction"),
        }
    interfaces, pairs = {}, set()
    for index, item in enumerate(_arr(_need(plan, "interfaces", "plan"), "interfaces", 0, 8192)):
        row = _map(item, f"interfaces[{index}]")
        interface_id = _text(_need(row, "interface_id", "interface"), "interface_id", 64)
        pair = _arr(_need(row, "blocks", "interface"), "interface blocks", 2, 2)
        first, second = (_text(value, "interface block", 64) for value in pair)
        key = frozenset((first, second))
        if (
            interface_id in interfaces
            or first == second
            or first not in blocks
            or second not in blocks
            or key in pairs
        ):
            raise ValueError("interfaces must be unique and known")
        pairs.add(key)
        interfaces[interface_id] = {"blocks": (first, second), "faces": []}
    review = _map(_need(plan, "review", "plan"), "review")
    plan_sha = _sha(_need(review, "plan_sha256", "review"), "review.plan_sha256")
    first_trial = []
    for index, value in enumerate(
        _arr(_need(review, "first_trial", "review"), "first_trial", 1, 128)
    ):
        block_id = _text(value, f"first_trial[{index}]", 64)
        if block_id in first_trial or block_id not in blocks:
            raise ValueError("first_trial blocks must be unique")
        if blocks[block_id]["sweep_direction"] is None:
            raise ValueError(f"{block_id} requires sweep_direction")
        first_trial.append(block_id)
    key_interfaces = []
    for index, value in enumerate(
        _arr(review.get("key_interfaces", []), "key_interfaces", 0, len(interfaces))
    ):
        interface_id = _text(value, f"key_interfaces[{index}]", 64)
        if interface_id in key_interfaces or interface_id not in interfaces:
            raise ValueError("unknown key interface")
        if not set(interfaces[interface_id]["blocks"]).intersection(first_trial):
            raise ValueError(f"{interface_id} misses first_trial")
        key_interfaces.append(interface_id)
    if len(first_trial) > 1 and not key_interfaces:
        raise ValueError("multiple first_trial blocks require key_interfaces")
    section_raw = _map(_need(review, "section", "review"), "section")
    origin = _vec(_need(section_raw, "origin", "section"), "section.origin", False)
    normal = _vec(_need(section_raw, "normal", "section"), "section.normal")
    u_axis = _vec(_need(section_raw, "u", "section"), "section.u")
    if not math.isclose(math.fsum(a * b for a, b in zip(normal, u_axis)), 0.0, abs_tol=1e-9):
        raise ValueError("section frame is not orthogonal")
    section = dict(section_raw)
    section.update(
        {
            "label": _text(_need(section_raw, "label", "section"), "section label", 45),
            "origin": origin,
            "normal": normal,
            "u": u_axis,
        }
    )
    title = _text(_need(review, "title", "review"), "title", 45)
    question = _text(_need(review, "question", "review"), "question", 95)
    reason = _text(_need(review, "reason", "review"), "reason", 95)
    camera = _vec(review.get("camera", (3, -5, 4)), "camera")
    paths = [review.get("source_step"), review.get("partition_step"), review.get("export_receipt")]
    return {
        "revision": revision,
        "title": title,
        "question": question,
        "reason": reason,
        "blocks": blocks,
        "interfaces": interfaces,
        "first_trial": first_trial,
        "key_interfaces": key_interfaces,
        "plan_sha256": plan_sha,
        "section": section,
        "camera": camera,
        "paths": paths,
    }


def _report_row(item, index):
    row = _map(item, f"data.blocks[{index}]")
    bounds = _arr(_need(row, "bounds_mm", "block"), "bounds_mm", 6, 6)
    result = {
        "block_id": _int(_need(row, "block_id", "block"), "block_id"),
        "volume_mm3": _num(_need(row, "volume_mm3", "block"), "volume", True),
        "center_mm": _vec(_need(row, "center_mm", "block"), "center", False),
        "bounds_mm": tuple(_num(value, "bounds_mm") for value in bounds),
        "face_count": _int(_need(row, "face_count", "block"), "face_count"),
    }
    if not all(result["bounds_mm"][i] < result["bounds_mm"][i + 3] for i in range(3)):
        raise ValueError("invalid bounds")
    return result


def _report_interface(item, index):
    row = _map(item, f"data.interfaces[{index}]")
    pair = _arr(_need(row, "blocks", "interface"), "interface blocks", 2, 2)
    return {
        "blocks": tuple(_int(value, "interface block") for value in pair),
        "area_mm2": _num(_need(row, "area_mm2", "interface"), "interface area", True),
        "surface_type": _text(_need(row, "surface_type", "interface"), "surface type", 64),
    }


def _receipt_data(data):
    rows = [
        _report_row(item, index)
        for index, item in enumerate(_arr(_need(data, "blocks", "data"), "data.blocks", 1, 128))
    ]
    interfaces = [
        _report_interface(item, index)
        for index, item in enumerate(
            _arr(_need(data, "interfaces", "data"), "data.interfaces", 0, 8192)
        )
    ]
    if len({row["block_id"] for row in rows}) != len(rows):
        raise ValueError("duplicate receipt blocks")
    counts = (
        _int(_need(data, "block_count", "data"), "block_count"),
        _int(_need(data, "shared_face_count", "data"), "shared_face_count", 0),
    )
    if counts != (len(rows), len(interfaces)):
        raise ValueError("receipt counts mismatch")
    partition_volume = _num(
        _need(data, "partition_volume_mm3", "data"), "partition_volume_mm3", True
    )
    source_volume = _num(_need(data, "source_volume_mm3", "data"), "source_volume_mm3", True)
    total = math.fsum(row["volume_mm3"] for row in rows)
    if not math.isclose(total, partition_volume, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("receipt volume mismatch")
    return rows, interfaces, partition_volume, source_volume


def _readback(readback, row_count, interface_count, require_volume_delta):
    readback = _map(readback, "step_readback")
    counts = (
        _int(_need(readback, "block_count", "readback"), "readback blocks"),
        _int(_need(readback, "shared_face_count", "readback"), "readback shared", 0),
    )
    if counts != (row_count, interface_count):
        raise ValueError("receipt readback counts mismatch")
    if readback.get("shared_topology_verified") is not True:
        raise ValueError("shared topology not verified")
    delta_value = (
        _need(readback, "sum_absolute_block_volume_delta_mm3", "readback")
        if require_volume_delta
        else readback.get("sum_absolute_block_volume_delta_mm3", 0)
    )
    volume_delta = _num(delta_value, "readback volume delta")
    budget = _num(
        _need(readback, "block_volume_budget_mm3", "readback"), "block_volume_budget_mm3", True
    )
    if not 0 <= volume_delta <= budget:
        raise ValueError("receipt readback volume delta exceeds its budget")
    return budget


def _surface_area_map(value, label):
    rows = _map(value, label)
    if not rows:
        raise ValueError(f"{label} must not be empty")
    result = {}
    for key, item in rows.items():
        surface_type = _text(key, label, 64)
        if surface_type in result:
            raise ValueError(f"{label} contains duplicate surface types")
        result[surface_type] = _num(item, label, True)
    return result


def _source_boundary(value, require_area_evidence):
    row = _map(value, "source_boundary")
    result = {
        "source_faces": _int(
            _need(row, "source_faces", "source_boundary"), "source_boundary.source_faces"
        ),
        "exterior_faces": _int(
            _need(row, "exterior_faces", "source_boundary"), "source_boundary.exterior_faces"
        ),
        "max_source_face_relative_area_delta": _num(
            _need(
                row,
                "max_source_face_relative_area_delta",
                "source_boundary",
            ),
            "source_boundary.max_source_face_relative_area_delta",
        ),
    }
    area_keys = (
        "source_surface_area_mm2",
        "exterior_surface_area_mm2",
        "source_surface_area_by_type_mm2",
        "exterior_surface_area_by_type_mm2",
    )
    has_area_evidence = any(key in row for key in area_keys)
    if require_area_evidence and not has_area_evidence:
        raise ValueError("external receipt requires source area evidence")
    if has_area_evidence:
        result.update(
            {
                "source_surface_area_mm2": _num(
                    _need(row, area_keys[0], "source_boundary"),
                    "source_boundary.source_surface_area_mm2",
                    True,
                ),
                "exterior_surface_area_mm2": _num(
                    _need(row, area_keys[1], "source_boundary"),
                    "source_boundary.exterior_surface_area_mm2",
                    True,
                ),
                "source_surface_area_by_type_mm2": _surface_area_map(
                    _need(row, area_keys[2], "source_boundary"),
                    "source_boundary.source_surface_area_by_type_mm2",
                ),
                "exterior_surface_area_by_type_mm2": _surface_area_map(
                    _need(row, area_keys[3], "source_boundary"),
                    "source_boundary.exterior_surface_area_by_type_mm2",
                ),
            }
        )
    return result


def _source_shape(value):
    row = _map(value, "source_shape")
    bounds = tuple(
        _num(item, "source_shape.bounds_mm")
        for item in _arr(
            _need(row, "bounds_mm", "source_shape"),
            "source_shape.bounds_mm",
            6,
            6,
        )
    )
    if not all(bounds[index] < bounds[index + 3] for index in range(3)):
        raise ValueError("source_shape.bounds_mm is invalid")
    solid_count = _int(
        _need(row, "solid_count", "source_shape"), "source_shape.solid_count"
    )
    if solid_count != 1:
        raise ValueError("source_shape must describe one solid")
    return {
        "solid_count": solid_count,
        "face_count": _int(
            _need(row, "face_count", "source_shape"), "source_shape.face_count"
        ),
        "edge_count": _int(
            _need(row, "edge_count", "source_shape"), "source_shape.edge_count"
        ),
        "bounds_mm": bounds,
        "volume_mm3": _num(
            _need(row, "volume_mm3", "source_shape"), "source_shape.volume_mm3", True
        ),
        "surface_area_mm2": _num(
            _need(row, "surface_area_mm2", "source_shape"),
            "source_shape.surface_area_mm2",
            True,
        ),
    }


def _ownership(value):
    row = _map(value, "ownership")
    result = {
        key: _int(_need(row, key, "ownership"), f"ownership.{key}", 0)
        for key in (
            "block_count",
            "block_face_uses",
            "distinct_face_count",
            "external_face_count",
            "shared_face_count",
            "shared_face_uses",
        )
    }
    if result["shared_face_uses"] != 2 * result["shared_face_count"]:
        raise ValueError("ownership shared-face uses are inconsistent")
    if result["block_face_uses"] != (
        result["external_face_count"] + result["shared_face_uses"]
    ):
        raise ValueError("ownership block-face uses are inconsistent")
    if result["distinct_face_count"] != (
        result["external_face_count"] + result["shared_face_count"]
    ):
        raise ValueError("ownership distinct-face count is inconsistent")
    return result


def _artifact_shas(receipt):
    return {
        _sha(_need(_map(item, "artifact"), "sha256", "artifact"), "artifact sha256")
        for item in _arr(_need(receipt, "artifacts", "receipt"), "artifacts", 1)
        if _map(item, "artifact").get("kind") == "partitioned_step"
    }


def _mcp_receipt(receipt, source_sha, partition_sha, plan_sha):
    if receipt.get("ok") is not True or receipt.get("status") != "exported" or receipt.get("error"):
        raise ValueError("receipt export failed")
    data = _map(_need(receipt, "data", "receipt"), "data")
    if data.get("length_unit") != "mm":
        raise ValueError("receipt length_unit must be mm")
    if _sha(_need(data, "source_sha256", "data"), "source_sha256") != source_sha:
        raise ValueError("source SHA mismatch")
    if _sha(_need(data, "plan_sha256", "data"), "plan_sha256") != plan_sha:
        raise ValueError("receipt plan_sha256 differs from review plan")
    if partition_sha not in _artifact_shas(receipt):
        raise ValueError("partition artifact SHA mismatch")
    rows, interfaces, partition_volume, source_volume = _receipt_data(data)
    total = math.fsum(row["volume_mm3"] for row in rows)
    budget = _readback(
        _need(data, "step_readback", "data"),
        len(rows),
        len(interfaces),
        False,
    )
    tolerance = budget / total
    if not 0 < tolerance < 1:
        raise ValueError("receipt tolerance is invalid")
    source_boundary = (
        _source_boundary(data["source_boundary"], False)
        if "source_boundary" in data
        else None
    )
    return {
        "contract": "mcp",
        "rows": rows,
        "interfaces": interfaces,
        "tolerance": tolerance,
        "volume_budget": budget,
        "source_volume": source_volume,
        "partition_volume": partition_volume,
        "source_boundary": source_boundary,
        "source_shape": None,
        "ownership": None,
    }


def _external_receipt(receipt, source_sha, partition_sha, plan_sha, revision):
    if receipt.get("receipt_contract") != _EXTERNAL_RECEIPT_CONTRACT:
        raise ValueError("unknown external receipt contract")
    producer = _map(_need(receipt, "producer", "receipt"), "producer")
    if producer.get("kind") != "external_script":
        raise ValueError("external receipt producer kind is invalid")
    _text(_need(producer, "name", "producer"), "producer.name", 160)
    _text(_need(producer, "version", "producer"), "producer.version", 80)
    _sha(
        _need(producer, "implementation_sha256", "producer"),
        "producer.implementation_sha256",
    )
    plan = _map(_need(receipt, "plan", "receipt"), "plan")
    if _int(_need(plan, "revision", "plan"), "plan.revision") != revision:
        raise ValueError("external receipt revision differs from review plan")
    if _sha(_need(plan, "plan_sha256", "plan"), "plan.plan_sha256") != plan_sha:
        raise ValueError("external receipt plan_sha256 differs from review plan")
    if _sha(_need(plan, "source_sha256", "plan"), "plan.source_sha256") != source_sha:
        raise ValueError("external receipt source SHA mismatch")
    if plan.get("length_unit") != "mm":
        raise ValueError("external receipt length_unit must be mm")
    relative_tolerance = _num(
        _need(plan, "relative_volume_tolerance", "plan"),
        "plan.relative_volume_tolerance",
        True,
    )
    if relative_tolerance >= 1:
        raise ValueError("plan.relative_volume_tolerance must be below 1")
    if partition_sha not in _artifact_shas(receipt):
        raise ValueError("external receipt partition artifact SHA mismatch")

    data = _map(_need(receipt, "data", "receipt"), "data")
    rows, interfaces, partition_volume, source_volume = _receipt_data(data)
    total = math.fsum(row["volume_mm3"] for row in rows)
    verification = _map(
        _need(receipt, "independent_verification", "receipt"),
        "independent_verification",
    )
    _text(
        _need(verification, "method", "independent_verification"),
        "independent_verification.method",
        160,
    )
    _text(
        _need(verification, "verifier", "independent_verification"),
        "independent_verification.verifier",
        160,
    )
    budget = _readback(
        _need(verification, "step_readback", "independent_verification"),
        len(rows),
        len(interfaces),
        True,
    )
    tolerance = budget / total
    if not math.isclose(
        tolerance,
        relative_tolerance,
        rel_tol=1e-9,
        abs_tol=1e-12,
    ):
        raise ValueError("external receipt tolerance differs from its plan")
    return {
        "contract": "external",
        "rows": rows,
        "interfaces": interfaces,
        "tolerance": tolerance,
        "volume_budget": budget,
        "source_volume": source_volume,
        "partition_volume": partition_volume,
        "source_boundary": _source_boundary(
            _need(verification, "source_boundary", "independent_verification"),
            True,
        ),
        "source_shape": _source_shape(
            _need(verification, "source_shape", "independent_verification")
        ),
        "ownership": _ownership(
            _need(verification, "ownership", "independent_verification")
        ),
    }


def _receipt(receipt, source_sha, partition_sha, plan_sha, revision):
    if "receipt_contract" in receipt:
        return _external_receipt(
            receipt,
            source_sha,
            partition_sha,
            plan_sha,
            revision,
        )
    return _mcp_receipt(receipt, source_sha, partition_sha, plan_sha)


def _metric_match(report, actual, length_tolerance, volume_budget):
    return (
        report["face_count"] == actual["face_count"]
        and abs(report["volume_mm3"] - actual["volume_mm3"]) <= volume_budget
        and math.dist(report["center_mm"], actual["center_mm"]) <= length_tolerance
        and math.dist(report["bounds_mm"], actual["bounds_mm"]) <= length_tolerance
    )


def _length_tolerance(rows, tolerance):
    lower = tuple(min(row["bounds_mm"][index] for row in rows) for index in range(3))
    upper = tuple(max(row["bounds_mm"][index] for row in rows) for index in range(3, 6))
    return math.dist(lower, upper) * tolerance


def _match_blocks(report_rows, actual_rows, tolerance, volume_budget):
    length_tolerance = _length_tolerance(report_rows, tolerance)
    mapping, delta = {}, 0.0
    for actual in actual_rows:
        matches = [
            row
            for row in report_rows
            if _metric_match(row, actual, length_tolerance, volume_budget)
        ]
        if len(matches) != 1 or matches[0]["block_id"] in mapping.values():
            raise ValueError("ambiguous block mapping")
        expected = matches[0]
        mapping[actual["block_id"]] = expected["block_id"]
        delta += abs(expected["volume_mm3"] - actual["volume_mm3"])
    if delta > volume_budget:
        raise ValueError("block-volume delta exceeds receipt budget")
    return mapping


def _check_signature(report, actual, mapping, tolerance):
    expected = sorted(
        (tuple(sorted(row["blocks"])), row["surface_type"], row["area_mm2"]) for row in report
    )
    found = sorted(
        (
            tuple(sorted(mapping[block] for block in row["blocks"])),
            row["surface_type"],
            row["area_mm2"],
        )
        for row in actual
    )
    if len(expected) != len(found) or any(
        left[:2] != right[:2] or not math.isclose(left[2], right[2], rel_tol=tolerance)
        for left, right in zip(expected, found)
    ):
        raise ValueError("interface signature mismatch")


def _face_area_by_type(faces):
    areas = defaultdict(float)
    for face in faces:
        areas[str(face.geomType())] += face.Area()
    return dict(sorted(areas.items()))


def _check_area_map(claimed, actual, tolerance, label):
    if set(claimed) != set(actual):
        raise ValueError(f"{label} surface types differ from the STEP")
    if any(
        not math.isclose(
            claimed[key],
            actual[key],
            rel_tol=tolerance,
            abs_tol=1e-9,
        )
        for key in claimed
    ):
        raise ValueError(f"{label} area differs from the STEP")


def _check_source_boundary(evidence, source_faces, exterior_faces, tolerance):
    if evidence is None:
        return
    if evidence["source_faces"] != source_faces:
        raise ValueError("source boundary face count differs from the source STEP")
    if evidence["exterior_faces"] != exterior_faces:
        raise ValueError("source boundary exterior count differs from the partition STEP")
    if not 0 <= evidence["max_source_face_relative_area_delta"] <= tolerance:
        raise ValueError("source boundary area delta exceeds the receipt tolerance")


def _check_external_evidence(
    evidence,
    source,
    source_row,
    external_faces,
    actual_rows,
    owners,
    actual_interfaces,
    tolerance,
    length_tolerance,
):
    source_faces = source.Faces()
    source_edges = source.Edges()
    source_area_by_type = _face_area_by_type(source_faces)
    exterior_area_by_type = _face_area_by_type(external_faces)
    source_area = math.fsum(source_area_by_type.values())
    exterior_area = math.fsum(exterior_area_by_type.values())

    shape = evidence["source_shape"]
    if shape["face_count"] != len(source_faces):
        raise ValueError("external source face count differs from the STEP")
    if shape["edge_count"] != len(source_edges):
        raise ValueError("external source edge count differs from the STEP")
    if math.dist(shape["bounds_mm"], source_row["bounds_mm"]) > length_tolerance:
        raise ValueError("external source bounds differ from the STEP")
    if not math.isclose(
        shape["volume_mm3"],
        source_row["volume_mm3"],
        rel_tol=tolerance,
        abs_tol=1e-9,
    ):
        raise ValueError("external source volume differs from the STEP")
    if not math.isclose(
        shape["surface_area_mm2"],
        source_area,
        rel_tol=tolerance,
        abs_tol=1e-9,
    ):
        raise ValueError("external source surface area differs from the STEP")

    boundary = evidence["source_boundary"]
    if not math.isclose(
        boundary["source_surface_area_mm2"],
        source_area,
        rel_tol=tolerance,
        abs_tol=1e-9,
    ):
        raise ValueError("external source surface area evidence differs from the STEP")
    if not math.isclose(
        boundary["exterior_surface_area_mm2"],
        exterior_area,
        rel_tol=tolerance,
        abs_tol=1e-9,
    ):
        raise ValueError("external exterior surface area differs from the STEP")
    _check_area_map(
        boundary["source_surface_area_by_type_mm2"],
        source_area_by_type,
        tolerance,
        "external source",
    )
    _check_area_map(
        boundary["exterior_surface_area_by_type_mm2"],
        exterior_area_by_type,
        tolerance,
        "external exterior",
    )

    ownership = evidence["ownership"]
    actual_ownership = {
        "block_count": len(actual_rows),
        "block_face_uses": sum(row["face_count"] for row in actual_rows),
        "distinct_face_count": len(owners),
        "external_face_count": len(external_faces),
        "shared_face_count": len(actual_interfaces),
        "shared_face_uses": 2 * len(actual_interfaces),
    }
    if ownership != actual_ownership:
        raise ValueError("external face ownership evidence differs from the STEP")


def _sorted_faces(faces):
    def key(face):
        box = face.BoundingBox()
        return (
            face.geomType(),
            face.Area(),
            box.xmin,
            box.ymin,
            box.zmin,
            box.xmax,
            box.ymax,
            box.zmax,
        )

    return sorted(faces, key=key)


def _check_external_cover(source, solids, source_volume, partition_volume, budget):
    union = solids[0] if len(solids) == 1 else solids[0].fuse(*solids[1:])
    common = source.intersect(union)
    if not union.isValid() or not common.isValid() or not common.Solids():
        raise ValueError("external partition coverage cannot be verified against the source")
    common_volume = math.fsum(solid.Volume() for solid in common.Solids())
    if max(abs(source_volume - common_volume), abs(partition_volume - common_volume)) > budget:
        raise ValueError("external partition does not preserve source coverage and non-overlap")


def load_review(plan_path: Path) -> dict:
    """Load a review plan and bind stable block IDs to exported STEP solids."""
    plan_path = _file(plan_path, "plan_path", Path.cwd(), _LIMIT["plan"])
    try:
        plan = _map(yaml.safe_load(plan_path.read_bytes()), "plan")
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError("plan_path is not readable YAML") from exc
    parsed = _parse_plan(plan)
    source_path = _file(parsed["paths"][0], "source_step", plan_path.parent, _LIMIT["geometry"])
    partition_path = _file(
        parsed["paths"][1], "partition_step", plan_path.parent, _LIMIT["geometry"]
    )
    receipt_path = _file(parsed["paths"][2], "export_receipt", plan_path.parent, _LIMIT["receipt"])
    source_sha, partition_sha = _sha_file(source_path), _sha_file(partition_path)
    try:
        receipt_bytes = receipt_path.read_bytes()
        receipt = json.loads(receipt_bytes.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("export_receipt is not valid JSON") from exc
    evidence = _receipt(_map(receipt, "receipt"), source_sha, partition_sha, parsed["plan_sha256"], parsed["revision"])
    report_rows, report_interfaces = evidence["rows"], evidence["interfaces"]
    tolerance, budget = evidence["tolerance"], evidence["volume_budget"]
    cad_to_plan = {row["cad_block_id"]: block_id for block_id, row in parsed["blocks"].items()}
    if set(cad_to_plan) != {row["block_id"] for row in report_rows}:
        raise ValueError("cad_block_id values must exactly cover receipt blocks")
    source_solids, source_rows, _ = solid_rows(read_step(source_path, shared=False), 1)
    partition_shape = read_step(partition_path, shared=True)
    solids, actual_rows, owners = solid_rows(partition_shape, len(parsed["blocks"]))
    actual_interfaces = shared_interfaces(actual_rows, owners)
    actual_to_report = _match_blocks(report_rows, actual_rows, tolerance, budget)
    _check_signature(report_interfaces, actual_interfaces, actual_to_report, tolerance)
    report_to_actual = {report: actual for actual, report in actual_to_report.items()}
    actual_to_plan = {actual: cad_to_plan[report] for actual, report in actual_to_report.items()}
    if set(actual_to_plan.values()) != set(parsed["blocks"]):
        raise ValueError("actual STEP does not map every plan block exactly once")
    actual_source_volume = source_rows[0]["volume_mm3"]
    actual_partition_volume = math.fsum(row["volume_mm3"] for row in actual_rows)
    if not all(
        math.isclose(left, right, rel_tol=tolerance, abs_tol=1e-9)
        for left, right in (
            (actual_source_volume, evidence["source_volume"]),
            (actual_partition_volume, evidence["partition_volume"]),
            (actual_source_volume, actual_partition_volume),
        )
    ):
        raise ValueError("source and partition STEP volumes disagree with the receipt")
    plan_pairs = {
        frozenset(row["blocks"]): interface_id for interface_id, row in parsed["interfaces"].items()
    }
    external, shared = defaultdict(list), defaultdict(list)
    for face, uses in owners.items():
        if len(uses) == 1:
            external[actual_to_plan[uses[0][0]]].append(face)
        else:
            interface_id = plan_pairs.get(frozenset(actual_to_plan[use[0]] for use in uses))
            if interface_id is None:
                pair = sorted(actual_to_plan[use[0]] for use in uses)
                raise ValueError(f"Unplanned STEP interface between blocks {pair}")
            shared[interface_id].append(face)
    if any(not shared[interface_id] for interface_id in parsed["interfaces"]):
        raise ValueError("a planned interface is absent from the actual STEP")
    shared_count, external_count = len(actual_interfaces), sum(map(len, external.values()))
    if sum(row["face_count"] for row in actual_rows) != external_count + 2 * shared_count:
        raise ValueError("actual STEP face ownership is incomplete")
    if len(owners) != external_count + shared_count:
        raise ValueError("actual STEP shared faces are not globally identified")
    source = source_solids[0]
    outer_faces = [face for faces in external.values() for face in faces]
    _check_source_boundary(evidence["source_boundary"], len(source.Faces()), external_count, tolerance)
    if evidence["contract"] == "external":
        _check_external_evidence(evidence, source, source_rows[0], outer_faces, actual_rows, owners,
                                 actual_interfaces, tolerance, _length_tolerance(source_rows, tolerance))
        _check_external_cover(source, solids, actual_source_volume, actual_partition_volume, budget)
    if (_sha_file(source_path) != source_sha or _sha_file(partition_path) != partition_sha
            or _sha_file(receipt_path) != hashlib.sha256(receipt_bytes).hexdigest()):
        raise ValueError("source STEP, partition STEP or receipt changed while loading")
    blocks = {}
    for block_id, row in parsed["blocks"].items():
        blocks[block_id] = {
            "label": row["label"],
            "sweep_direction": row["sweep_direction"],
            "solid": solids[report_to_actual[row["cad_block_id"]] - 1],
        }
    faces = {block_id: _sorted_faces(external[block_id]) for block_id in parsed["blocks"]}
    interfaces = {
        interface_id: {"blocks": row["blocks"], "faces": _sorted_faces(shared[interface_id])}
        for interface_id, row in parsed["interfaces"].items()
    }
    return {
        "revision": parsed["revision"],
        "title": parsed["title"],
        "question": parsed["question"],
        "reason": parsed["reason"],
        "source": source,
        "blocks": blocks,
        "faces": faces,
        "interfaces": interfaces,
        "shared_face_count": shared_count,
        "first_trial": parsed["first_trial"],
        "key_interfaces": parsed["key_interfaces"],
        "camera": parsed["camera"],
        "section": parsed["section"],
        "source_sha256": source_sha,
        "partition_sha256": partition_sha,
        "source_step_path": str(source_path),
        "step_path": str(partition_path),
        "export_receipt": str(receipt_path),
        "plan_sha256": parsed["plan_sha256"],
    }


__all__ = ["load_review"]
