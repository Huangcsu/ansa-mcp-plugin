"""Run one STEP partition or read-only symmetry check with CadQuery and OCP."""

import json
import math
import sys
from collections import defaultdict
from hashlib import sha256
from importlib.metadata import version
from itertools import chain
from pathlib import Path


def read_step(path, *, shared):
    import cadquery as cq
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    if not Interface_Static.SetIVal_s("read.step.nonmanifold", int(shared)):
        raise RuntimeError("Cannot configure STEP shared topology readback")
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("OpenCascade could not read the STEP file")
    reader.SetSystemLengthUnit(1.0)  # millimetres
    if not reader.TransferRoots():
        raise ValueError("STEP file contains no transferable geometry")
    return cq.Shape.cast(reader.OneShape())


def _unsigned(vector):
    unit = vector.normalized()
    components = unit.toTuple()
    sign_component = components[max(range(3), key=lambda index: abs(components[index]))]
    return -unit if sign_component < 0 else unit


def face_geometry(faces):
    """Return normalized plane and cylinder axis directions by one-based face ID."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from cadquery import Vector

    planes = {}
    cylinders = {}
    for index, face in enumerate(faces, start=1):
        kind = face.geomType()
        if kind == "PLANE":
            planes[index] = _unsigned(face.normalAt())
        elif kind == "CYLINDER":
            direction = BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction()
            cylinders[index] = _unsigned(Vector(direction.X(), direction.Y(), direction.Z()))
    return planes, cylinders


def _add_axis(axes, direction, evidence, alignment):
    direction = _unsigned(direction)
    for axis in axes:
        if abs(axis[0].dot(direction)) >= alignment:
            axis[1].append(evidence)
            return
    axes.append((direction, [evidence]))


def geometric_axes(faces, *, angle_tolerance_deg, planes=None, cylinders=None, edge_owners=None):
    """Extract reusable feature-axis candidates from planar and cylindrical faces."""
    if not 0 < angle_tolerance_deg < 45:
        raise ValueError("axis angle tolerance must be between 0 and 45 degrees")
    alignment = math.cos(math.radians(angle_tolerance_deg))
    if planes is None or cylinders is None:
        planes, cylinders = face_geometry(faces)
    if edge_owners is None:
        edge_owners = defaultdict(list)
        for index, face in enumerate(faces, start=1):
            for edge in face.Edges():
                edge_owners[edge].append(index)

    axes = []
    for index, direction in planes.items():
        _add_axis(axes, direction, {"kind": "planar_face_normal", "faces": [index]}, alignment)
    for index, direction in cylinders.items():
        _add_axis(axes, direction, {"kind": "cylinder_axis", "faces": [index]}, alignment)
    neighbors = {tuple(sorted(indices)) for indices in edge_owners.values() if len(indices) == 2}
    for first, second in sorted(neighbors):
        if first in planes and second in planes and abs(planes[first].dot(planes[second])) < alignment:
            _add_axis(
                axes,
                planes[first].cross(planes[second]),
                {"kind": "adjacent_planar_normals_cross", "faces": [first, second]},
                alignment,
            )
    return axes


def make_cutter(cut):
    import cadquery as cq
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    if cut["kind"] == "plane":
        normal = cut["normal"]
        scale = max(abs(value) for value in normal)
        plane = gp_Pln(gp_Pnt(*cut["origin"]), gp_Dir(*(value / scale for value in normal)))
        return BRepBuilderAPI_MakeFace(plane).Face()

    points = [cq.Vector(*point) for point in cut["corners"]]
    face = cq.Face.makeFromWires(cq.Wire.makePolygon([*points, points[0]]))
    if face.geomType() != "PLANE" or not face.isValid() or not face.Area() > 0:
        raise ValueError("Sheet corners must bound one valid planar face in perimeter order")
    return face.wrapped


def solid_rows(shape, limit):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    solids = shape.Solids()
    if not 1 <= len(solids) <= limit:
        raise ValueError(f"Expected 1 to {limit} STEP solids, found {len(solids)}")
    for entities in ("Faces", "Edges", "Vertices"):
        attached = set(chain.from_iterable(getattr(solid, entities)() for solid in solids))
        if attached != set(getattr(shape, entities)()):
            raise ValueError("Geometry contains entities outside the solid boundaries")

    rows = []
    owners = defaultdict(list)
    for block_id, solid in enumerate(solids, start=1):
        if not solid.isValid():
            raise ValueError(f"Block {block_id} is invalid")
        # Integrate the trimmed surfaces adaptively so STEP reparametrization
        # does not dominate the block volume and centroid comparisons.
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid.wrapped, properties, 1e-9, True)
        volume = properties.Mass()
        if not math.isfinite(volume) or volume <= 0:
            raise ValueError(f"Block {block_id} is invalid or has no positive volume")
        faces, edges = solid.Faces(), solid.Edges()
        for face in faces:
            owners[face].append((block_id, face.wrapped.Orientation()))
        box = solid.BoundingBox()
        center = properties.CentreOfMass()
        rows.append({
            "block_id": block_id, "volume_mm3": volume, "center_mm": (center.X(), center.Y(), center.Z()),
            "bounds_mm": (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax),
            "face_count": len(faces), "min_face_area_mm2": min(face.Area() for face in faces),
            "min_edge_length_mm": min(edge.Length() for edge in edges),
        })
    return solids, rows, owners


def interfaces(rows, owners):
    pairs = []
    neighbours = defaultdict(set)
    for face, uses in owners.items():
        if len(uses) == 1:
            continue
        if len(uses) != 2 or uses[0][0] == uses[1][0] or uses[0][1] == uses[1][1]:
            raise ValueError("A partition face does not have two distinct, oppositely oriented owners")
        first, second = sorted(use[0] for use in uses)
        pairs.append({"blocks": (first, second), "area_mm2": face.Area(), "surface_type": face.geomType()})
        neighbours[first].add(second)
        neighbours[second].add(first)

    seen, pending = {1}, [1]
    while pending:
        adjacent = neighbours[pending.pop()] - seen
        seen.update(adjacent)
        pending.extend(adjacent)
    if len(seen) != len(rows):
        raise ValueError("The resulting blocks are not connected by shared faces")
    return sorted(pairs, key=lambda item: (item["blocks"], item["surface_type"], item["area_mm2"]))


def source_boundary(source, owners, splitter):
    import cadquery as cq

    external = {face for face, uses in owners.items() if len(uses) == 1}
    tracked = set()
    max_area_delta = 0.0
    originals = source.Faces()
    for original in originals:
        fragments = {cq.Shape.cast(face) for face in splitter.Modified(original.wrapped)} or {original}
        if not fragments <= external or tracked.intersection(fragments):
            raise ValueError("Partition boundary is inconsistent with OpenCascade source-face history")
        if any(fragment.geomType() != original.geomType() for fragment in fragments):
            raise ValueError("A partition exterior face changed CAD surface type")
        tracked.update(fragments)
        area = original.Area()
        if area > 0:
            delta = abs(math.fsum(face.Area() for face in fragments) - area) / area
            max_area_delta = max(max_area_delta, delta)
    if tracked != external:
        raise ValueError("Some partition exterior faces cannot be traced to the source")
    return {"source_faces": len(originals), "exterior_faces": len(external),
            "max_source_face_relative_area_delta": max_area_delta}


def write_shared_step(shape, path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    writer = STEPControl_Writer()
    # A partition is one part. ANSA can open an assembly wrapper around
    # non-manifold shells successfully but import no faces.
    if not Interface_Static.SetIVal_s("write.step.assembly", 0):
        raise RuntimeError("Cannot disable the STEP assembly wrapper")
    if not Interface_Static.SetIVal_s("write.step.nonmanifold", 1):
        raise RuntimeError("Cannot enable shared topology in the STEP writer")
    if writer.Transfer(shape.wrapped, STEPControl_AsIs) != IFSelect_RetDone or writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("OpenCascade failed to write the partitioned STEP file")


def verify_roundtrip(path, rows, pairs, tolerance):
    _, reopened, owners = solid_rows(read_step(path, shared=True), len(rows))
    if len(reopened) != len(rows):
        raise ValueError("STEP readback changed the number of blocks")
    reopened_pairs = interfaces(reopened, owners)
    span = math.dist(tuple(min(row["bounds_mm"][i] for row in rows) for i in range(3)),
                     tuple(max(row["bounds_mm"][i] for row in rows) for i in range(3, 6)))
    length_tolerance = span * tolerance
    volume_budget = math.fsum(row["volume_mm3"] for row in rows) * tolerance
    volume_deltas = []
    mapping = {}
    for actual in reopened:
        matches = [row for row in rows if row["face_count"] == actual["face_count"]
                   and abs(row["volume_mm3"] - actual["volume_mm3"]) <= volume_budget
                   and math.dist(row["center_mm"], actual["center_mm"]) <= length_tolerance
                   and math.dist(row["bounds_mm"], actual["bounds_mm"]) <= length_tolerance]
        if len(matches) != 1 or matches[0]["block_id"] in mapping.values():
            raise ValueError("STEP readback cannot uniquely match each original partition block")
        match = matches[0]
        mapping[actual["block_id"]] = match["block_id"]
        volume_deltas.append(abs(match["volume_mm3"] - actual["volume_mm3"]))
    total_delta = math.fsum(volume_deltas)
    if total_delta > volume_budget:
        raise ValueError("STEP readback exceeds the aggregate block-volume tolerance")

    def signature(items, block_ids):
        return sorted((tuple(sorted(block_ids[ident] for ident in row["blocks"])),
                       row["surface_type"], row["area_mm2"]) for row in items)

    expected = signature(pairs, {row["block_id"]: row["block_id"] for row in rows})
    actual = signature(reopened_pairs, mapping)
    if len(expected) != len(actual) or any(
        lhs[:2] != rhs[:2] or not math.isclose(lhs[2], rhs[2], rel_tol=tolerance)
        for lhs, rhs in zip(expected, actual)
    ):
        raise ValueError("STEP readback changed shared-face ownership, surface type or area")
    return {"block_count": len(reopened), "shared_face_count": len(reopened_pairs), "shared_topology_verified": True,
            "sum_absolute_block_volume_delta_mm3": total_delta, "block_volume_budget_mm3": volume_budget}


def _normalized_vector(values, label):
    from cadquery import Vector

    if type(values) not in (list, tuple) or len(values) != 3:
        raise ValueError(f"{label} must contain three coordinates")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise ValueError(f"{label} coordinates must be finite numbers")
    vector = Vector(*values)
    length = vector.Length
    if not math.isfinite(length) or length <= 1e-12:
        raise ValueError(f"{label} must be nonzero")
    return vector / length


def _normalized_angle(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("rotation angle_deg must be finite")
    angle = math.fmod(float(value), 360.0)
    if angle <= -180.0:
        angle += 360.0
    elif angle > 180.0:
        angle -= 360.0
    if math.isclose(angle, 0.0, abs_tol=1e-12):
        raise ValueError("rotation angle_deg must not be a full-turn no-op")
    return angle


def _normalize_symmetry_candidate(candidate):
    if type(candidate) is not dict:
        raise ValueError("symmetry candidate must be an object")
    kind = candidate.get("kind")
    origin = candidate.get("origin")
    if type(origin) not in (list, tuple) or len(origin) != 3:
        raise ValueError("symmetry candidate origin must contain three coordinates")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in origin):
        raise ValueError("symmetry candidate origin coordinates must be finite numbers")
    origin = tuple(float(value) for value in origin)
    if kind == "mirror":
        normal = _normalized_vector(candidate.get("normal"), "mirror normal")
        transform = {"kind": "mirror", "origin": origin, "normal": normal.toTuple()}
    elif kind == "rotation":
        axis = _normalized_vector(candidate.get("axis"), "rotation axis")
        transform = {
            "kind": "rotation",
            "origin": origin,
            "axis": axis.toTuple(),
            "angle_deg": _normalized_angle(candidate.get("angle_deg")),
        }
    else:
        raise ValueError("symmetry candidate kind must be mirror or rotation")
    return transform


def _transform_key(transform):
    values = [*transform["origin"]]
    if transform["kind"] == "mirror":
        values.extend(transform["normal"])
    else:
        values.extend(transform["axis"])
        values.append(transform["angle_deg"])
    return transform["kind"], tuple(round(value, 12) for value in values)


def _discovered_symmetry_candidates(solid, center, angle_tolerance_deg, limit):
    from cadquery import Vector

    faces = solid.Faces()
    feature_axes = geometric_axes(faces, angle_tolerance_deg=angle_tolerance_deg)
    canonical = (
        ("x", Vector(1, 0, 0)),
        ("y", Vector(0, 1, 0)),
        ("z", Vector(0, 0, 1)),
    )
    selected = []
    alignment = math.cos(math.radians(angle_tolerance_deg))

    def add(direction, name, evidence):
        direction = _unsigned(direction)
        for existing, existing_name, existing_evidence in selected:
            if abs(existing.dot(direction)) >= alignment:
                existing_evidence.extend(evidence)
                return
        selected.append((direction, name, list(evidence)))

    for name, direction in canonical:
        evidence = [{"kind": "world_axis_probe", "axis": name}]
        for axis, axis_evidence in feature_axes:
            if abs(axis.dot(direction)) >= alignment:
                evidence.extend(axis_evidence)
        add(direction, name, evidence)
    for index, (axis, evidence) in enumerate(feature_axes, start=1):
        add(axis, f"feature_{index}", evidence)

    # Four axes are sufficient to cover x/y/z plus one geometry-derived
    # direction. Mirror candidates are listed before rotations so the bounded
    # discovery set remains deterministic.
    selected = selected[:4]
    candidates = []
    for axis, name, evidence in selected:
        if len(candidates) >= limit:
            break
        candidates.append({
            "source": "discovered",
            "discovery_axis": name,
            "evidence": evidence,
            "transform": {
                "kind": "mirror",
                "origin": center,
                "normal": axis.toTuple(),
            },
        })
    for axis, name, evidence in selected:
        if len(candidates) >= limit:
            break
        candidates.append({
            "source": "discovered",
            "discovery_axis": name,
            "evidence": evidence,
            "transform": {
                "kind": "rotation",
                "origin": center,
                "axis": axis.toTuple(),
                "angle_deg": 180.0,
            },
        })
    return candidates


def _shape_topology(shape):
    return {
        "solid_count": len(shape.Solids()),
        "face_count": len(shape.Faces()),
        "edge_count": len(shape.Edges()),
        "vertex_count": len(shape.Vertices()),
    }


def _difference_result(difference):
    solids = difference.Solids()
    shells = difference.Shells()
    faces = difference.Faces()
    edges = difference.Edges()
    vertices = difference.Vertices()
    if not solids:
        if faces or edges or vertices:
            raise RuntimeError("Symmetry difference returned non-closed residual geometry")
        return {
            "volume_mm3": 0.0,
            "face_count": 0,
            "result_state": "empty",
        }
    if any(not solid.isValid() for solid in solids):
        raise RuntimeError("Symmetry difference returned an invalid solid")
    attached_shells = set(chain.from_iterable(solid.Shells() for solid in solids))
    attached_faces = set(chain.from_iterable(solid.Faces() for solid in solids))
    attached_edges = set(chain.from_iterable(solid.Edges() for solid in solids))
    attached_vertices = set(chain.from_iterable(solid.Vertices() for solid in solids))
    if attached_shells != set(shells) or attached_faces != set(faces) \
            or attached_edges != set(edges) or attached_vertices != set(vertices):
        raise RuntimeError("Symmetry difference contains geometry outside closed solids")
    volume = math.fsum(solid.Volume() for solid in solids)
    if not math.isfinite(volume):
        raise RuntimeError("OpenCascade returned a non-finite symmetry difference volume")
    return {
        "volume_mm3": volume,
        "face_count": len(faces),
        "result_state": "closed_solids",
    }


def _difference(shape, tool, tolerance):
    import cadquery as cq
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    operation = BRepAlgoAPI_Cut(shape.wrapped, tool.wrapped)
    operation.SetFuzzyValue(tolerance)
    operation.SetNonDestructive(True)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        raise RuntimeError("OpenCascade could not complete the symmetry difference")
    difference = cq.Shape.cast(operation.Shape())
    return _difference_result(difference)


def _tolerance_gate(source_row, linear_tolerance_mm):
    if type(linear_tolerance_mm) not in (int, float) or not math.isfinite(linear_tolerance_mm) \
            or linear_tolerance_mm <= 0:
        raise ValueError("linear_tolerance_mm must be finite and positive")
    bounds = source_row["bounds_mm"]
    dimensions = [bounds[index + 3] - bounds[index] for index in range(3)]
    visible_scale = min(
        [value for value in dimensions if value > 0]
        + [source_row["min_edge_length_mm"], math.sqrt(source_row["min_face_area_mm2"])]
    )
    max_linear_tolerance = visible_scale * 1e-3
    if linear_tolerance_mm > max_linear_tolerance:
        raise ValueError(
            "linear_tolerance_mm is too large for the visible geometry: "
            f"{linear_tolerance_mm:.10g} > {max_linear_tolerance:.10g} "
            f"mm ({visible_scale:.10g} mm scale, maximum ratio 1e-3)"
        )
    return {
        "visible_scale_mm": visible_scale,
        "maximum_linear_tolerance_mm": max_linear_tolerance,
        "maximum_ratio": 1e-3,
        "accepted": True,
    }


def _evaluate_symmetry_candidate(source, source_topology, source_volume, source_area,
                                 linear_tolerance_mm, relative_volume_tolerance, candidate):
    import cadquery as cq
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    transform = _normalize_symmetry_candidate(candidate["transform"])
    report = {
        "source": candidate["source"],
        "evidence": candidate.get("evidence", []),
        "transform": transform,
    }
    if "discovery_axis" in candidate:
        report["discovery_axis"] = candidate["discovery_axis"]
    try:
        operation = gp_Trsf()
        if transform["kind"] == "mirror":
            operation.SetMirror(gp_Ax2(gp_Pnt(*transform["origin"]), gp_Dir(*transform["normal"])))
        else:
            operation.SetRotation(
                gp_Ax1(gp_Pnt(*transform["origin"]), gp_Dir(*transform["axis"])),
                math.radians(transform["angle_deg"]),
            )
        builder = BRepBuilderAPI_Transform(source.wrapped, operation, True)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise RuntimeError("OpenCascade could not create the transformed solid")
        transformed = cq.Shape.cast(builder.Shape())
        if not transformed.isValid():
            raise RuntimeError("The transformed shape is invalid")

        transformed_topology = _shape_topology(transformed)
        transformed_volume = math.fsum(solid.Volume() for solid in transformed.Solids())
        transformed_area = math.fsum(face.Area() for face in transformed.Faces())
        left_difference = _difference(source, transformed, linear_tolerance_mm)
        right_difference = _difference(transformed, source, linear_tolerance_mm)
        symmetric_volume = left_difference["volume_mm3"] + right_difference["volume_mm3"]
        relative_volume_budget = source_volume * relative_volume_tolerance
        surface_tolerance_volume_budget = source_area * linear_tolerance_mm
        effective_volume_budget = min(
            relative_volume_budget,
            surface_tolerance_volume_budget,
        )
        within_relative_budget = symmetric_volume <= relative_volume_budget
        within_surface_tolerance_budget = symmetric_volume <= surface_tolerance_volume_budget
        symmetric = within_relative_budget and within_surface_tolerance_budget
        relative_fraction = symmetric_volume / source_volume
        report.update({
            "status": "symmetric" if symmetric else "not_symmetric",
            "shape_match": {
                "method": "bidirectional_open_cascade_solid_difference",
                "source_volume_mm3": source_volume,
                "transformed_volume_mm3": transformed_volume,
                "volume_delta_mm3": abs(source_volume - transformed_volume),
                "surface_area_delta_mm2": abs(source_area - transformed_area),
                "source_topology": source_topology,
                "transformed_topology": transformed_topology,
                "topology_counts_preserved": transformed_topology == source_topology,
                "left_only_volume_mm3": left_difference["volume_mm3"],
                "right_only_volume_mm3": right_difference["volume_mm3"],
                "symmetric_difference_volume_mm3": symmetric_volume,
                "symmetric_difference_volume_fraction": relative_fraction,
                "relative_volume_budget_mm3": relative_volume_budget,
                "surface_tolerance_volume_budget_mm3": surface_tolerance_volume_budget,
                "effective_volume_budget_mm3": effective_volume_budget,
                "within_relative_volume_budget": within_relative_budget,
                "within_surface_tolerance_budget": within_surface_tolerance_budget,
                "left_only_result": left_difference["result_state"],
                "right_only_result": right_difference["result_state"],
                "left_only_face_count": left_difference["face_count"],
                "right_only_face_count": right_difference["face_count"],
                "linear_fuzzy_tolerance_mm": linear_tolerance_mm,
                "within_tolerance": symmetric,
            },
            "reason": (
                "within_all_shape_tolerances"
                if symmetric
                else "symmetric_difference_exceeds_one_or_more_tolerance_budgets"
            ),
        })
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        report.update({
            "status": "unverified",
            "reason": str(exc)[:1000],
            "shape_match": None,
        })
    return report


def symmetry(request, *, source_path=None):
    """Check bounded mirror and finite-rotation candidates without modifying STEP."""
    source_path = Path(source_path or "source.step")
    digest = sha256(source_path.read_bytes()).hexdigest()
    shapes, rows, _ = solid_rows(read_step(source_path, shared=False), 1)
    source = shapes[0]
    if sha256(source_path.read_bytes()).hexdigest() != digest:
        raise ValueError("source STEP changed while checking symmetry")

    tolerance_gate = _tolerance_gate(rows[0], request["linear_tolerance_mm"])
    explicit = list(request.get("symmetry_candidates") or [])
    discovered = []
    if request["discover_symmetry"]:
        discovered = _discovered_symmetry_candidates(
            source,
            rows[0]["center_mm"],
            request["axis_angle_tolerance_deg"],
            8,
        )
    candidates = []
    seen = set()
    for collection, default_source in ((explicit, "explicit"), (discovered, "discovered")):
        for index, candidate in enumerate(collection, start=1):
            transform = _normalize_symmetry_candidate(candidate.get("transform", candidate))
            key = _transform_key(transform)
            if key in seen:
                continue
            seen.add(key)
            row = dict(candidate) if default_source == "discovered" else {
                "source": default_source,
                "evidence": [{"kind": "explicit_request"}],
                "transform": transform,
            }
            row["candidate_id"] = f"{default_source}_{transform['kind']}_{index}"
            candidates.append(row)
    if not candidates:
        raise ValueError("symmetry requires explicit candidates or discover_symmetry=true")
    if len(candidates) > 24:
        raise ValueError("symmetry check is limited to 24 unique candidates")

    source_topology = _shape_topology(source)
    source_area = math.fsum(face.Area() for face in source.Faces())
    evaluated = [
        _evaluate_symmetry_candidate(
            source,
            source_topology,
            rows[0]["volume_mm3"],
            source_area,
            request["linear_tolerance_mm"],
            request["relative_volume_tolerance"],
            candidate,
        )
        for candidate in candidates
    ]
    for candidate_id, report in zip((candidate["candidate_id"] for candidate in candidates), evaluated):
        report["candidate_id"] = candidate_id
    counts = {status: sum(row["status"] == status for row in evaluated)
              for status in ("symmetric", "not_symmetric", "unverified")}
    kernel = {package: version(package) for package in ("cadquery", "cadquery-ocp")}
    return {
        "status": "checked",
        "read_only": True,
        "source_sha256": digest,
        "kernel": kernel,
        "length_unit": "mm",
        "source_scope": "single_closed_solid",
        "source_volume_mm3": rows[0]["volume_mm3"],
        "source_topology": source_topology,
        "bounds_mm": rows[0]["bounds_mm"],
        "volume_centroid_mm": rows[0]["center_mm"],
        "linear_tolerance_mm": request["linear_tolerance_mm"],
        "relative_volume_tolerance": request["relative_volume_tolerance"],
        "axis_angle_tolerance_deg": request["axis_angle_tolerance_deg"],
        "tolerance_gate": tolerance_gate,
        "match_acceptance": (
            "symmetric_difference_volume_mm3 must independently satisfy both "
            "relative_volume_budget_mm3 and surface_tolerance_volume_budget_mm3"
        ),
        "discovery": {
            "enabled": request["discover_symmetry"],
            "candidate_limit": 8,
            "rotation_angles_deg": [180.0],
            "axes": "world x/y/z probes plus geometry-derived face axes, all through the volume centroid",
            "aabb_role": "diagnostic bounds only; no symmetry verdict is derived from the bounding box",
        },
        "candidate_count": len(evaluated),
        "candidate_limit": 24,
        "summary": counts,
        "candidates": evaluated,
        "unverified": [
            "对称结论只覆盖单一闭合实体的上下边界；未核对材料、厚度方向、层组、连接、载荷或边界条件。",
            "只比较变换后的实体形状，不建立面、边或特征的一一对应，也不证明可安全复制。",
            "未自动切分、复制或导出 STEP，未导入 ANSA，公共面和 MapBlock 适用性未核实。",
            "包围盒仅作诊断信息，不作为对称性证据。",
        ],
    }


def partition(request):
    import cadquery as cq
    from OCP.BOPAlgo import BOPAlgo_Splitter
    from OCP.Message import Message_Fail, Message_Warning

    # Bind the exact staged bytes, normalized tool input and geometry runtime.
    kernel = {package: version(package) for package in ("cadquery", "cadquery-ocp")}
    inputs = {"source_sha256": sha256(Path("source.step").read_bytes()).hexdigest(),
              "cuts": request["cuts"], "fuzzy_tolerance_mm": request["fuzzy_tolerance_mm"],
              "relative_volume_tolerance": request["relative_volume_tolerance"], "kernel": kernel,
              "implementation_sha256": sha256(Path(__file__).read_bytes()).hexdigest()}
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    if request["action"] == "export" and request["expected_plan_sha256"] != digest:
        return {"error": {"code": "CAD_PLAN_MISMATCH", "message": "STEP, cutters, tolerances or kernel changed since preview"}}

    shapes, source_rows, _ = solid_rows(read_step(Path("source.step"), shared=False), 1)
    source = shapes[0]
    splitter = BOPAlgo_Splitter()
    splitter.SetNonDestructive(True)
    splitter.SetFuzzyValue(request["fuzzy_tolerance_mm"])
    splitter.AddArgument(source.wrapped)
    for cut in request["cuts"]:
        splitter.AddTool(make_cutter(cut))
    splitter.Perform()
    if splitter.HasErrors() or splitter.HasWarnings():
        report = splitter.GetReport()
        diagnostics = []
        for label, gravity in (("errors", Message_Fail), ("warnings", Message_Warning)):
            keys = sorted({alert.GetMessageKey() for alert in report.GetAlerts(gravity)})
            if keys:
                visible_keys = ", ".join(keys[:8])
                if len(keys) > 8:
                    visible_keys += f" (+{len(keys) - 8} more)"
                diagnostics.append(f"{label}: {visible_keys}")
        detail = f" ({' | '.join(diagnostics)})" if diagnostics else ""
        raise ValueError(
            f"OpenCascade rejected solid partition with {len(request['cuts'])} cutter(s){detail}"
        )
    shape = cq.Shape.cast(splitter.Shape())
    _, rows, owners = solid_rows(shape, 128)
    if len(rows) < 2:
        raise ValueError("The cutting surfaces did not separate the source into closed blocks")
    total = math.fsum(row["volume_mm3"] for row in rows)
    original = source_rows[0]["volume_mm3"]
    tolerance = request["relative_volume_tolerance"]
    if not math.isclose(total, original, rel_tol=tolerance):
        raise ValueError(f"Partition volume disagrees with source: {total:.10g} vs {original:.10g} mm³")
    pairs = interfaces(rows, owners)
    report = {"plan_sha256": digest, "source_sha256": inputs["source_sha256"], "kernel": kernel,
              "length_unit": "mm", "source_volume_mm3": original, "partition_volume_mm3": total,
              "block_count": len(rows), "shared_face_count": len(pairs), "blocks": rows, "interfaces": pairs,
              "source_boundary": source_boundary(source, owners, splitter)}
    if request["action"] == "export":
        path = Path("partition.step")
        write_shared_step(shape, path)
        report["step_readback"] = verify_roundtrip(path, rows, pairs, tolerance)
    return {"data": report}


def execute(request):
    if request.get("action") == "symmetry":
        return {"data": symmetry(request)}
    return partition(request)


def main():
    request = None
    try:
        request = json.load(sys.stdin)
        result = execute(request)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, ImportError):
            code = "CAD_KERNEL_UNAVAILABLE"
        elif type(request) is dict and request.get("action") == "symmetry":
            code = "CAD_SYMMETRY_REJECTED"
        else:
            code = "CAD_PARTITION_REJECTED"
        result = {"error": {"code": code, "message": str(exc)[:1000]}}
    Path("response.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
