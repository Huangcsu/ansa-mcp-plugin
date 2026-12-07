"""Suggest cuts from STEP geometry without running a solid partition."""

import argparse
from collections import defaultdict
from hashlib import file_digest
from itertools import combinations, product
import json
import math
from pathlib import Path

from .cad_partition_worker import make_cutter, read_step, solid_rows


def _unsigned(vector):
    unit = vector.normalized()
    components = unit.toTuple()
    sign_component = components[max(range(3), key=lambda index: abs(components[index]))]
    return -unit if sign_component < 0 else unit


def _face_geometry(faces):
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
    for axis in axes:
        if abs(axis[0].dot(direction)) >= alignment:
            axis[1].append(evidence)
            return
    axes.append((direction, [evidence]))


def _plane(face, normal):
    return {"kind": "plane", "origin": face.Center().toTuple(), "normal": normal.toTuple()}


def _support_planes(faces, planes, axes, box, tolerance, limit):
    from cadquery import Vector

    corners = [Vector(*xyz) for xyz in product(
        (box.xmin, box.xmax), (box.ymin, box.ymax), (box.zmin, box.zmax)
    )]
    candidates = []
    for direction, evidence in axes:
        locations = []
        for item in evidence:
            if item["kind"] != "planar_face_normal":
                continue
            index = item["faces"][0]
            normal = planes[index]
            center = faces[index - 1].Center()
            offset = center.dot(normal)
            positions = [corner.dot(normal) for corner in corners]
            if not min(positions) + tolerance < offset < max(positions) - tolerance:
                continue
            for position, prior_normal, indices in locations:
                if prior_normal.dot(normal) >= 1.0 - 1e-12 and abs(offset - position) <= tolerance:
                    indices.append(index)
                    break
            else:
                locations.append((offset, normal, [index]))
        for offset, normal, indices in sorted(locations, key=lambda item: item[0]):
            face = faces[indices[0] - 1]
            candidates.append({
                "axis": direction.toTuple(),
                "support_faces": indices,
                "projected_offset_mm": offset,
                "cuts": [_plane(face, normal)],
            })
            if len(candidates) >= limit:
                return candidates
    return candidates


def _inside_on_both_sides(solid, point, direction, probe, tolerance):
    delta = direction.normalized() * probe
    return (solid.isInside(point + delta, tolerance)
            and solid.isInside(point - delta, tolerance))


def _sections(solid, cut):
    from cadquery import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.TopTools import TopTools_ListOfShape

    arguments = TopTools_ListOfShape()
    arguments.Append(solid.wrapped)
    tools = TopTools_ListOfShape()
    tools.Append(make_cutter(cut))
    common = BRepAlgoAPI_Common()
    common.SetArguments(arguments)
    common.SetTools(tools)
    common.SetNonDestructive(True)
    common.Build()
    if not common.IsDone() or common.Shape().IsNull():
        return []
    return Shape.cast(common.Shape()).Faces()


def _section_cut(section, plane):
    """Keep straight four-sided loops local when they fit the existing sheet schema."""
    from cadquery import Vertex, Wire
    from OCP.BRepTools import BRepTools_WireExplorer

    boundary = section.outerWire()
    edges = boundary.Edges()
    if section.innerWires() or len(edges) != 4 or any(edge.geomType() != "LINE" for edge in edges):
        return plane
    explorer = BRepTools_WireExplorer(boundary.wrapped)
    corners = []
    while explorer.More():
        corners.append(Vertex(explorer.CurrentVertex()).toTuple())
        explorer.Next()
    if len(set(corners)) != 4 or not Wire.makePolygon(corners, close=True).isValid():
        return plane
    return {"kind": "sheet", "corners": corners}


def _concave(solid, edge, faces, probe, tolerance, alignment):
    point = edge.positionAt(0.5)
    left, right = (face.normalAt(point) for face in faces)
    if abs(left.dot(right)) >= alignment:
        return False
    mixed = left - right
    if not _inside_on_both_sides(solid, point, mixed, probe, tolerance):
        return False
    outward = (left + right).normalized() * probe
    return not solid.isInside(point + outward, tolerance) and solid.isInside(point - outward, tolerance)


def _feature_candidates(solid, faces, planes, edges, tolerance, alignment, scale, limit):
    from cadquery import Vertex

    candidates = []
    unresolved = []
    sections = {}
    for index, (edge, owning_faces) in enumerate(edges.items(), start=1):
        if len(owning_faces) != 2:
            continue
        probe = max(20 * tolerance, min(scale * 1e-5, edge.Length() / 1000))
        if edge.Length() <= 4 * probe:
            continue
        adjacent = [faces[face - 1] for face in owning_faces]
        if not _concave(solid, edge, adjacent, probe, tolerance, alignment):
            continue
        points = [Vertex.makeVertex(*edge.positionAt(fraction).toTuple()) for fraction in (0.25, 0.5, 0.75)]
        found = False
        for face_index in owning_faces:
            normal = planes.get(face_index)
            if normal is None:
                continue
            plane = _plane(faces[face_index - 1], normal)
            if face_index not in sections:
                sections[face_index] = _sections(solid, plane)
            for section in sections[face_index]:
                loop = section.outerWire()
                if not loop.IsClosed() or not section.isValid() or section.Area() <= tolerance**2:
                    continue
                if any(loop.distance(point) > tolerance for point in points):
                    continue
                if not _inside_on_both_sides(solid, section.Center(), normal, probe, tolerance):
                    continue  # A coincident exterior face is not an interior section.
                found = True
                cut = _section_cut(section, plane)
                candidate = next((item for item in candidates if item["cuts"] == [cut]), None)
                if candidate is not None:
                    candidate["feature_edges"].append(index)
                    continue
                candidates.append({
                    "feature_edges": [index],
                    "support_face": face_index,
                    "plane_section_face_count": len(sections[face_index]),
                    "section_area_mm2": section.Area(),
                    "loop_edges_mm": [[point.toTuple() for point in part.sample(9)[0]] for part in loop.Edges()],
                    "cuts": [cut],
                })
                if len(candidates) >= limit:
                    return candidates, unresolved
        if not found:
            unresolved.append({"feature_edge": index, "adjacent_faces": owning_faces,
                               "reason": "no_supported_planar_interior_loop"})
    return candidates, unresolved


def suggest_cuts(source, *, limit=12, linear_tolerance_mm=1e-6, angle_tolerance_deg=1.0):
    """Return separate candidate lists. Each entry is an independent preview input."""
    source = Path(source).resolve(strict=True)
    if source.suffix.lower() not in {".step", ".stp"} or not source.is_file():
        raise ValueError("source must be a STEP file")
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if not math.isfinite(linear_tolerance_mm) or linear_tolerance_mm <= 0:
        raise ValueError("linear tolerance must be finite and positive")
    if not 0 < angle_tolerance_deg < 45:
        raise ValueError("angular tolerance must be between 0 and 45 degrees")

    with source.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    solids, _, _ = solid_rows(read_step(source, shared=False), 1)
    solid = solids[0]
    with source.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("source STEP changed while reading")

    faces = solid.Faces()
    edges = defaultdict(list)
    for index, face in enumerate(faces, start=1):
        for edge in face.Edges():
            edges[edge].append(index)
    planes, cylinders = _face_geometry(faces)
    alignment = math.cos(math.radians(angle_tolerance_deg))
    axes = []
    for index, direction in planes.items():
        _add_axis(axes, direction, {"kind": "planar_face_normal", "faces": [index]}, alignment)
    for index, direction in cylinders.items():
        _add_axis(axes, direction, {"kind": "cylinder_axis", "faces": [index]}, alignment)
    neighbors = {tuple(sorted(indices)) for indices in edges.values() if len(indices) == 2}
    for first, second in sorted(neighbors):
        if first in planes and second in planes and abs(planes[first].dot(planes[second])) < alignment:
            _add_axis(axes, _unsigned(planes[first].cross(planes[second])),
                      {"kind": "adjacent_planar_normals_cross", "faces": [first, second]}, alignment)

    box = solid.BoundingBox()
    sweep = _support_planes(faces, planes, axes, box, linear_tolerance_mm, limit)
    features, unresolved = _feature_candidates(
        solid, faces, planes, edges, linear_tolerance_mm, alignment, box.DiagonalLength, limit,
    )
    return {
        "status": "candidates_only",
        "source_path": str(source),
        "source_sha256": digest,
        "length_unit": "mm",
        "limit_per_kind": limit,
        "linear_tolerance_mm": linear_tolerance_mm,
        "angle_tolerance_deg": angle_tolerance_deg,
        "sweep_axes": [{"axis": direction.toTuple(), "evidence": evidence} for direction, evidence in axes],
        "sweep_candidates": sweep,
        "feature_loop_candidates": features,
        "unresolved_concave_features": unresolved,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="STEP input containing one valid solid")
    parser.add_argument("--limit", type=int, default=12, help="candidate limit per kind")
    parser.add_argument("--linear-tolerance-mm", type=float, default=1e-6)
    parser.add_argument("--angle-tolerance-deg", type=float, default=1.0)
    args = parser.parse_args()
    try:
        report = suggest_cuts(**vars(args))
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
