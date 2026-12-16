"""Compose a revision-bound partition review from the verified CAD geometry."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import cadquery as cq
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from PIL import Image, ImageColor, ImageDraw, ImageFont, PngImagePlugin
import vtk
from vtk.util.numpy_support import vtk_to_numpy

from review_geometry import load_review


PALETTE = ("#74C2C9", "#E8BA74", "#94A9D1", "#B3CC8C", "#D6A2BB", "#AFC5B8")
PAGE = "#EDF2F5"
INK = "#19344A"
MUTED = "#516779"
LINE = "#38556A"
SECTION = "#007F81"
INTERFACE = "#C04224"
WHITE = "#FFFFFF"
TILE = (828, 328)


def rgb(color):
    return tuple(value / 255 for value in ImageColor.getrgb(color))


def cad_mesh(faces, tolerance):
    points = vtk.vtkPoints()
    cells = vtk.vtkCellArray()
    for face in faces:
        vertices, triangles = face.tessellate(tolerance, 0.16)
        offset = points.GetNumberOfPoints()
        for vertex in vertices:
            points.InsertNextPoint(*vertex.toTuple())
        for triangle in triangles:
            cells.InsertNextCell(3)
            for index in triangle:
                cells.InsertCellPoint(offset + index)
    mesh = vtk.vtkPolyData()
    mesh.SetPoints(points)
    mesh.SetPolys(cells)
    return mesh


def sample_edges(edges, tolerance):
    curves = []
    for edge in edges:
        samples, _ = edge.sample(float(tolerance))
        curve = [point.toTuple() for point in samples]
        if len(curve) < 2:
            continue
        if edge.IsClosed() and curve[0] != curve[-1]:
            curve.append(curve[0])
        curves.append(curve)
    return curves


def lines_actor(curves, color, thickness):
    points = vtk.vtkPoints()
    cells = vtk.vtkCellArray()
    for curve in curves:
        cells.InsertNextCell(len(curve))
        for point in curve:
            cells.InsertCellPoint(points.InsertNextPoint(*point))
    data = vtk.vtkPolyData()
    data.SetPoints(points)
    data.SetLines(cells)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(data)
    mapper.SetResolveCoincidentTopologyToPolygonOffset()
    mapper.SetRelativeCoincidentTopologyLineOffsetParameters(0, -3)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*rgb(color))
    actor.GetProperty().SetLineWidth(thickness)
    actor.GetProperty().LightingOff()
    return actor


def face_actor(faces, color, tolerance):
    normals = vtk.vtkPolyDataNormals()
    normals.SetInputData(cad_mesh(faces, tolerance))
    normals.ConsistencyOn()
    normals.ComputePointNormalsOn()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(normals.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*rgb(color))
    actor.GetProperty().SetAmbient(0.45)
    actor.GetProperty().SetDiffuse(0.55)
    return actor


def bounds(shapes):
    boxes = [shape.BoundingBox() for shape in shapes]
    return np.array([
        [min(box.xmin for box in boxes), min(box.ymin for box in boxes), min(box.zmin for box in boxes)],
        [max(box.xmax for box in boxes), max(box.ymax for box in boxes), max(box.zmax for box in boxes)],
    ])


def render_view(groups, viewport, direction, overlays, anchors, tolerance):
    """Render real B-rep boundaries over a depth-tested CAD surface."""
    direction = np.asarray(direction, dtype=float)
    direction /= np.linalg.norm(direction)
    up_axis = np.array((0, 0, 1) if abs(direction[2]) < 0.95 else (0, 1, 0))
    right = np.cross(up_axis, direction)
    right /= np.linalg.norm(right)
    up = np.cross(direction, right)
    center = viewport.mean(axis=0)
    corners = np.array(list(product(*viewport.T))) - center
    scale = max(abs(corners @ up).max(), abs(corners @ right).max() * TILE[1] / TILE[0])
    renderer = vtk.vtkRenderer()
    renderer.SetBackground(*rgb(WHITE))
    renderer.SetUseFXAA(True)
    camera = renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    camera.SetFocalPoint(*center)
    camera.SetPosition(*(center + direction * (np.linalg.norm(viewport[1] - viewport[0]) * 3)))
    camera.SetViewUp(*up)
    camera.SetParallelScale(scale * 1.18)

    for faces, color in groups:
        renderer.AddActor(face_actor(faces, color, tolerance))
    # Shared exterior edges are drawn once. Tessellation edges stay invisible.
    edges = dict.fromkeys(edge for faces, _ in groups for face in faces for edge in face.Edges())
    renderer.AddActor(lines_actor(sample_edges(edges, tolerance), LINE, 1.25))
    for curves, color, thickness in overlays:
        renderer.AddActor(lines_actor(curves, color, thickness))
    renderer.ResetCameraClippingRange()

    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetMultiSamples(0)
    window.SetSize(*TILE)
    window.AddRenderer(renderer)
    try:
        window.Render()
        grab = vtk.vtkWindowToImageFilter()
        grab.SetInput(window)
        grab.ReadFrontBufferOff()
        grab.Update()
        array = vtk_to_numpy(grab.GetOutput().GetPointData().GetScalars())
        image = Image.fromarray(array.reshape((TILE[1], TILE[0], 3))[::-1].copy())
        pixels = {}
        for key, point in anchors.items():
            renderer.SetWorldPoint(*point, 1.0)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            pixels[key] = (x, TILE[1] - y)
    finally:
        window.Finalize()
    return image, pixels


def intersect_edges(shape, plane):
    section = BRepAlgoAPI_Section(shape.wrapped, plane, False)
    section.Build()
    if not section.IsDone():
        raise ValueError("OpenCascade failed to compute the section intersection")
    result = section.Shape()
    return [] if result.IsNull() else cq.Shape.cast(result).Edges()


def plane_faces(shape, plane):
    result = cq.Workplane(plane).newObject([shape]).section()
    return [face for section in result.vals() for face in section.Faces()]


def label(draw, xy, text, font, color=INK):
    x, y = xy
    size = draw.textbbox((0, 0), text, font=font, anchor="lt")
    width, height = size[2] + 16, size[3] + 10
    margin = width / 2 + 6
    x = max(margin, min(x, TILE[0] - margin))
    y = max(20, min(y, TILE[1] - 23))
    draw.rounded_rectangle((x - width / 2, y - height / 2, x + width / 2, y + height / 2),
                           radius=6, fill=WHITE, outline=color, width=1)
    draw.text((x, y), text, font=font, fill=color, anchor="mm")


def draw_section(data, plane, occ_plane, colors, tolerance, font):
    faces = {key: plane_faces(block["solid"], plane) for key, block in data["blocks"].items()}
    if any(not faces[key] for key in data["first_trial"]):
        raise ValueError("The section must cross the interiors of all first-trial blocks")
    traces = {}
    for key in data["key_interfaces"]:
        interface = data["interfaces"][key]
        for face in interface["faces"]:
            if face.geomType() != "PLANE":
                continue
            parallel = abs(plane.zDir.dot(face.normalAt())) > 1 - 1e-8
            on_plane = abs(plane.toLocalCoords(face.Center()).z) < 1e-7
            if parallel and on_plane:
                raise ValueError(f"The section is coplanar with {key}. Choose a plane across both blocks")
        edges = [edge for face in interface["faces"] for edge in intersect_edges(face, occ_plane)]
        traces[key] = sample_edges(edges, tolerance)
        if not traces[key]:
            raise ValueError(f"The section must cross shared interface {key}")

    outer = sample_edges(intersect_edges(data["source"], occ_plane), tolerance)
    if not outer:
        raise ValueError("The section does not intersect the source")

    def local(point):
        p = plane.toLocalCoords(cq.Vector(*point))
        return (p.x, p.y)

    points = np.asarray([local(p) for curve in outer for p in curve])
    low, high = points.min(axis=0), points.max(axis=0)
    extent = high - low
    if min(extent) <= 0:
        raise ValueError("The section did not produce an area in the drawing plane")
    mid = (high + low) / 2
    scale = min((TILE[0] - 120) / extent[0], (TILE[1] - 105) / extent[1])

    def project(point):
        x, y = local(point) - mid
        return (TILE[0] / 2 + x * scale, TILE[1] / 2 - y * scale)

    image = Image.new("RGB", TILE, WHITE)
    draw = ImageDraw.Draw(image)
    for key, shape_faces in faces.items():
        for face in shape_faces:
            verts, triangles = face.tessellate(tolerance, 0.16)
            projected = [project(v.toTuple()) for v in verts]
            for triangle in triangles:
                draw.polygon([projected[i] for i in triangle], fill=colors[key])
        for curve in sample_edges(dict.fromkeys(edge for face in shape_faces for edge in face.Edges()), tolerance):
            draw.line([project(p) for p in curve], fill=LINE, width=2)
    for curve in outer:
        draw.line([project(p) for p in curve], fill=INK, width=2)
    for key, curves in traces.items():
        for curve in curves:
            draw.line([project(p) for p in curve], fill=INTERFACE, width=4)
        curve = max(curves, key=lambda pts: np.linalg.norm(np.asarray(pts[-1]) - pts[0]))
        x, y = project(curve[len(curve) // 2])
        label(draw, (x, y - 33), key, font, INTERFACE)
    for key in data["first_trial"]:
        face = max(faces[key], key=lambda item: item.Area())
        x, y = project(face.Center().toTuple())
        label(draw, (x, y + 19), key, font)

    target_length = max(extent) / 4
    decade = 10 ** int(np.floor(np.log10(target_length)))
    bar_length = max(k * decade for k in (1, 2, 5) if k * decade <= target_length)
    length = scale * bar_length
    draw.line((29, 303, 29 + length, 303), fill=INK, width=3)
    for x in (29, 29 + length):
        draw.line((x, 299, x, 307), fill=INK, width=2)
    draw.text((29 + length + 9, 303), f"{bar_length:g} mm", font=font, fill=MUTED, anchor="lm")
    return image


def draw_arrow(draw, start, end, text, font, color):
    x, y = start
    bx, by = end
    distance = np.hypot(bx - x, by - y)
    if distance < 12:
        raise ValueError(f"Camera hides the arrow for {text}")
    ux, uy = (bx - x) / distance, (by - y) / distance
    draw.line((x, y, bx, by), fill=WHITE, width=8)
    draw.line((x, y, bx, by), fill=color, width=4)
    draw.polygon([(bx, by), (bx-12*ux-6*uy, by-12*uy+6*ux),
                  (bx-12*ux+6*uy, by-12*uy-6*ux)], fill=color)
    label(draw, (x-15*ux, y-15*uy+14), text, font, color)


def fitted_text(draw, position, text, font, width, fill=INK):
    while draw.textlength(text, font=font) > width and font.size > 13:
        font = font.font_variant(size=font.size - 1)
    if draw.textlength(text, font=font) > width:
        raise ValueError("Review text exceeds the available figure width")
    draw.text(position, text, font=font, fill=fill)


def pick_font(explicit):
    paths = [explicit] if explicit else [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    for path in paths:
        if path.is_file():
            return ImageFont.truetype(str(path), 22)
    raise ValueError("No Chinese font found. Pass --font with a local TTF, TTC, or OTF file")


def compose(data, font):
    source, blocks = data["source"], data["blocks"]
    colors = {key: PALETTE[index % len(PALETTE)] for index, key in enumerate(blocks)}
    common = bounds([source, *(block["solid"] for block in blocks.values())])
    tolerance = max(np.linalg.norm(common[1] - common[0]) / 2000, 1e-5)
    section = data["section"]
    plane = cq.Plane(origin=section["origin"], xDir=section["u"], normal=section["normal"])
    occ_plane = gp_Pln(gp_Pnt(*section["origin"]), gp_Dir(*section["normal"]))
    trace = sample_edges(intersect_edges(source, occ_plane), tolerance)
    overlays = [(trace, SECTION, 2.3)]
    first_trial = data["first_trial"]
    interface_curves = [
        (sample_edges(dict.fromkeys(edge for f in data["interfaces"][key]["faces"] for edge in f.Edges()),
                      tolerance), INTERFACE, 2.5)
        for key in data["key_interfaces"]
    ]
    if not trace:
        raise ValueError("The section does not intersect the source")
    sight = np.asarray(data["camera"])
    normal = np.asarray(section["normal"])
    cut_point = np.asarray(max((p for curve in trace for p in curve), key=lambda p: np.dot(sight, p)))
    view_along_cut = abs(np.dot(sight / np.linalg.norm(sight), normal)) > 0.96
    section_anchors = {} if view_along_cut else {
        "end": cut_point,
        "start": cut_point + normal * np.linalg.norm(common[1] - common[0]) * 0.15,
    }
    before, section_pixels = render_view([(source.Faces(), "#CCD8DF")], common, data["camera"],
                                          overlays, section_anchors, tolerance)
    if section_pixels:
        draw_arrow(ImageDraw.Draw(before), section_pixels["start"], section_pixels["end"],
                   section["label"], font.font_variant(size=16), SECTION)
    anchors = {key: block["solid"].Center().toTuple()
               for key, block in blocks.items() if len(blocks) <= 8 or key in first_trial}
    after, placed = render_view([(data["faces"][key], colors[key]) for key in blocks],
                                common, data["camera"], overlays + interface_curves, anchors, tolerance)
    labels = ImageDraw.Draw(after)
    for key, point in placed.items():
        label(labels, point, key, font.font_variant(size=16))

    trial_solids = [blocks[key]["solid"] for key in first_trial]
    face_sets = [solid.Faces() for solid in trial_solids]
    trial_owners = Counter(face for faces in face_sets for face in faces)
    trial_groups = [([face for face in faces if trial_owners[face] == 1], colors[key])
                    for key, faces in zip(first_trial, face_sets)]
    direction = np.asarray(data["camera"])
    if any(abs(np.dot(direction / np.linalg.norm(direction), blocks[key]["sweep_direction"])) > 0.9
           for key in first_trial):
        direction = np.array((3.0, -5.0, 3.4))
    detail_anchors = {}
    for key, solid in zip(first_trial, trial_solids):
        lo, hi = bounds([solid])
        sweep = np.asarray(blocks[key]["sweep_direction"])
        delta = sweep * np.linalg.norm(hi - lo) * 0.19
        center = np.asarray(solid.Center().toTuple())
        detail_anchors[key + "-start"] = center - delta
        detail_anchors[key + "-end"] = center + delta
    detail, projected = render_view(trial_groups, bounds(trial_solids), direction, interface_curves,
                                    detail_anchors, tolerance)
    detail_draw = ImageDraw.Draw(detail)
    for key in first_trial:
        draw_arrow(detail_draw, projected[key + "-start"], projected[key + "-end"],
                   key, font.font_variant(size=16), INK)
    cross_section = draw_section(data, plane, occ_plane, colors, tolerance, font.font_variant(size=16))

    page = Image.new("RGB", (1760, 1158), PAGE)
    draw = ImageDraw.Draw(page)
    fitted_text(draw, (40, 27), data["title"], font.font_variant(size=45), 1680)
    draw.text((42, 91), f"几何分块评审  /  R{data['revision']}  /  mm  /  {len(blocks)} 个体块  ·  "
              f"{data['shared_face_count']} 张共享面", font=font, fill=MUTED)
    interface_legend = "  ·  橙红线为关键接口" if data["key_interfaces"] else ""
    panels = (
        (40, 146, "原始几何", "青绿线  " + section["label"] + " 实际剖切迹线", before),
        (892, 146, "切后装配" if len(blocks) > 1 else "首验体块", "同视角、同尺度  ·  深色线为 CAD 边", after),
        (40, 562, f"{section['label']} 等比例剖面", "孔槽保留空白" + interface_legend, cross_section),
        (892, 562, "首验块组局部", "深蓝箭头为拟定扫掠方向" + interface_legend, detail),
    )
    for x, y, title, description, image in panels:
        draw.rounded_rectangle((x, y, x + TILE[0], y + 400), radius=14, fill=WHITE)
        fitted_text(draw, (x + 20, y + 13), title, font.font_variant(size=26), TILE[0] - 40)
        page.paste(image, (x, y + 52))
        fitted_text(draw, (x + 20, y + 379), description, font.font_variant(size=15), TILE[0] - 40, MUTED)

    trial_text = "首验  " + "  ·  ".join(key + " " + blocks[key]["label"] for key in first_trial)
    fitted_text(draw, (42, 977), trial_text, font.font_variant(size=19), 1660, INK)
    if data["key_interfaces"]:
        interface_text = "关键面  " + "  ·  ".join(
            key + "  " + " 与 ".join(data["interfaces"][key]["blocks"]) for key in data["key_interfaces"])
        fitted_text(draw, (42, 1007), interface_text, font.font_variant(size=19), 1660, INTERFACE)
    fitted_text(draw, (42, 1040), "待确认  " + data["question"], font.font_variant(size=24), 1660)
    fitted_text(draw, (42, 1090), "方案依据  " + data["reason"], font.font_variant(size=21), 1660, MUTED)
    return page


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, help="Optional local Chinese font")
    parser.add_argument("--backup-path", type=Path,
                        help="Print the switch review JSON for a new .ansa backup; no ANSA access")
    args = parser.parse_args(argv)
    try:
        backup = args.backup_path
        if backup is not None and (
            not backup.is_absolute() or backup.suffix.lower() != ".ansa"
            or not backup.parent.is_dir() or backup.exists() or backup.is_symlink()
        ):
            raise ValueError("Choose an absolute, unused .ansa backup path in an existing directory")
        if args.output.suffix.lower() != ".png" or args.output.exists():
            raise ValueError("Choose a new PNG output path")
        plan_digest = sha256(args.plan.read_bytes()).hexdigest()
        data = load_review(args.plan)
        figure = compose(data, pick_font(args.font))
        if sha256(args.plan.read_bytes()).hexdigest() != plan_digest:
            raise ValueError("The review plan changed during rendering")
        metadata = PngImagePlugin.PngInfo()
        for key in ("revision", "source_sha256", "partition_sha256", "plan_sha256"):
            metadata.add_text(key, str(data[key]))
        metadata.add_text("review_plan_sha256", plan_digest)
        metadata.add_itxt("first_trial", json.dumps(data["first_trial"], ensure_ascii=False))
        metadata.add_itxt("key_interfaces", json.dumps(data["key_interfaces"], ensure_ascii=False))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=args.output.parent, prefix=".review-", delete=False) as output:
            staged = Path(output.name)
        try:
            figure.save(staged, format="PNG", pnginfo=metadata)
            if os.name == "nt":
                staged.rename(args.output)
            else:
                os.link(staged, args.output)
        finally:
            staged.unlink(missing_ok=True)
    except (OSError, ValueError, RuntimeError, OverflowError) as error:
        print(f"Cannot produce the partition review: {error}", file=sys.stderr)
        return 1
    if backup is None:
        print(args.output.resolve())
    else:
        review = {
            "phase": "switch", "summary": data["question"], "plan_revision": data["revision"],
            "plan_path": str(args.plan.resolve()), "plan_sha256": plan_digest,
            "review_image": str(args.output.resolve()),
            "review_image_sha256": sha256(args.output.read_bytes()).hexdigest(),
            "cad_plan_sha256": data["plan_sha256"], "backup_path": str(backup),
            **{key: data[key] for key in ("source_step_path", "step_path", "export_receipt")},
        }
        print(json.dumps(review, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
