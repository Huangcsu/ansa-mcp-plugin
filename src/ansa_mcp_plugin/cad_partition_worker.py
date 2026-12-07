"""Run one STEP partition in a Python environment with CadQuery and OCP."""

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


def partition(request):
    import cadquery as cq
    from OCP.BOPAlgo import BOPAlgo_Splitter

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
        raise ValueError("OpenCascade reported errors or warnings during solid partition")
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


def main():
    try:
        result = partition(json.load(sys.stdin))
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        code = "CAD_KERNEL_UNAVAILABLE" if isinstance(exc, ImportError) else "CAD_PARTITION_REJECTED"
        result = {"error": {"code": code, "message": str(exc)[:1000]}}
    Path("response.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
