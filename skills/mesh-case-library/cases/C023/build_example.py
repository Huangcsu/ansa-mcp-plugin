"""C023 原创教学几何，单位 mm。尺寸为演示假设。需要 CadQuery 2.8。"""
from pathlib import Path
import argparse
import math
import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder


def pieces():
    # A 横孔座。两侧沉台使穿孔沿程出现两次截面变化。
    a = (cq.Workplane("XZ").moveTo(0, 0).lineTo(18, 0).lineTo(18, 32)
         .lineTo(0, 32).threePointArc((-16, 16), (0, 0)).close().extrude(16, both=True))
    for y, radius, length in [(-16, 8, 32), (-16, 12, 4), (12, 12, 4)]:
        a = a.cut(cq.Solid.makeCylinder(radius, length, (0, y, 16), (0, 1, 0)))

    def disk(x, radius, height):
        return cq.Workplane("XY").center(x, 0).circle(radius).extrude(height)

    # B 立孔座。以半圆柱面接到底板与中筋。
    boss = disk(36, 16, 32)
    b = cq.Workplane("XY").center(27, 0).rect(18, 32).extrude(32).union(boss).cut(disk(36, 9, 32))
    # C 板、D 半环、E 筋。筋尖在半环外缘之前落到底板。
    end = disk(94, 16, 10)
    # 板端埋入两圆柱后再裁剪，避免板边与圆柱相切形成零角尖端。
    plate = cq.Workplane("XY").center(65, 0).rect(50, 28).extrude(5)
    c = plate.cut(boss).cut(end)
    d = end.cut(disk(94, 10, 10)).intersect(cq.Workplane("XY").center(86, 0).rect(16, 32).extrude(10))
    e = (cq.Workplane("XZ").polyline([(46, 5), (46, 23), (76, 5)])
         .close().extrude(2.5, both=True).cut(boss))
    blocks = [part.val() for part in (a, b, c, d, e)]
    assert all(len(block.Solids()) == 1 for block in blocks)
    return [block.Solids()[0] for block in blocks]


def interfaces(shape):
    solids = shape.Solids()
    assert len(solids) == 5 and all(s.isValid() and s.Volume() > 0 for s in solids)
    # 按重心位置辨认块，独立于 STEP 文件中的枚举顺序。
    labels = {}
    for s in solids:
        p = s.Center()
        name = "A" if p.x < 18 else "B" if p.x < 45 else "D" if p.x > 78 else "C" if p.z < 5 else "E"
        labels[name] = s
    assert set(labels) == set("ABCDE")
    owners = {}
    for name, solid in labels.items():
        for face in solid.Faces():
            owners.setdefault(face, []).append(name)
    assert all(len(v) <= 2 for v in owners.values())
    areas = {}
    for face, names in owners.items():
        if len(names) == 2:
            pair = "".join(sorted(names))
            areas[pair] = areas.get(pair, 0) + face.Area()
    assert set(areas) == {"AB", "BC", "BE", "CE", "CD"}, areas
    return areas


def build():
    blocks = pieces()
    whole = blocks[0].fuse(*blocks[1:]).clean()
    assert whole.isValid() and len(whole.Solids()) == 1
    builder = BOPAlgo_Builder()
    for s in blocks:
        builder.AddArgument(s.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("共享拓扑构造存在内核错误或警告")
    group = cq.Shape.cast(builder.Shape())
    assert math.isclose(whole.Volume(), group.Volume(), rel_tol=1e-7)
    return whole, group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="尚不存在的输出目录")
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    whole, group = build()
    before = interfaces(group)
    # 导出整件 STEP；分区保留原生 BREP 的共享面身份。
    whole.exportStep(str(out / "whole.step"))
    single = cq.importers.importStep(str(out / "whole.step")).vals()
    if len(single) != 1 or len(single[0].Solids()) != 1 or not single[0].isValid():
        raise RuntimeError("整件 STEP 重读失败")
    path = str(out / "candidate.brep")
    if not group.exportBrep(path):
        raise RuntimeError("分区 BREP 写出失败")
    check = cq.Shape.importBrep(path)
    if not check.isValid():
        raise RuntimeError("分区 BREP 无效")
    for shape in (single[0], check):
        if not math.isclose(whole.Volume(), shape.Volume(), rel_tol=1e-7):
            raise RuntimeError("重读体积不符")
        print(len(shape.Solids()), round(shape.Volume(), 5))
    for key, area in sorted(interfaces(check).items()):
        if not math.isclose(area, before[key], rel_tol=1e-7):
            raise RuntimeError("接口面积不符")
        print(key, round(area, 5))
