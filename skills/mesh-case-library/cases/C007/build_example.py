"""C007 原创教学几何，单位 mm。尺寸为教学假设。CadQuery 2.8。"""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

X, Z = (1, 0, 0), (0, 0, 1)


def box(dx, dy, dz, corner):
    return cq.Solid.makeBox(dx, dy, dz, corner)


def half_arch(side):
    """左/右半拱，X 方向以 0 为切面。"""
    if side == "left":
        points = ((-58, 22), (0, 22), (0, 128))
        arc = ((-41.0121933088, 111.0121933088), (-58, 70))
    else:
        points = ((58, 22), (0, 22), (0, 128))
        arc = ((41.0121933088, 111.0121933088), (58, 70))
    plane = cq.Workplane("XY").moveTo(*points[0]).lineTo(*points[1]).lineTo(*points[2])
    plane = plane.threePointArc(*arc).close()
    return plane.extrude(42).val()


def tools():
    # 工具均在厚度两端外伸，避免贴面布尔留下盲孔或盲槽。
    bore = cq.Solid.makeCylinder(34, 46, (0, 70, -2), Z)
    slot = box(12, 100, 46, (-6, 70, -2))
    notch = box(72, 10, 64, (-36, 0, -11))
    ear_bore = cq.Solid.makeCylinder(5, 140, (-70, 144, 21), X)
    return bore, slot, notch, ear_bore


def ear(side):
    """每侧一根 18 x 50 x 42 竖耳，中央保留 12 mm 开缝。"""
    x = -24 if side == "left" else 6
    return box(18, 50, 42, (x, 110, 0))


def pieces():
    bore, slot, notch, ear_bore = tools()
    lower = 22
    depth = 62
    z0 = -10
    left_base = box(78, lower, depth, (-78, 0, z0)).cut(notch).clean()
    right_base = box(78, lower, depth, (0, 0, z0)).cut(notch).clean()
    left_upper = (half_arch("left").fuse(ear("left")).clean()
                  .cut(bore).cut(slot).cut(ear_bore).clean())
    right_upper = (half_arch("right").fuse(ear("right")).clean()
                   .cut(bore).cut(slot).cut(ear_bore).clean())
    return [left_upper, right_upper, left_base, right_base]


def build():
    parts = pieces()
    if any(not p.isValid() or len(p.Solids()) != 1 for p in parts):
        raise ValueError("每个分区必须是单个有效实体")

    bore, slot, notch, ear_bore = tools()
    raw = (half_arch("left").fuse(ear("left"), half_arch("right"), ear("right"))
           .clean())
    base = box(156, 22, 62, (-78, 0, -10))
    whole = raw.fuse(base).clean().cut(bore).cut(slot).cut(notch).cut(ear_bore).clean()
    if not whole.isValid() or len(whole.Solids()) != 1:
        raise ValueError("整件不是单个有效实体")

    builder = BOPAlgo_Builder()
    for part in parts:
        builder.AddArgument(part.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("共享拓扑构造出现内核错误或告警")
    group = cq.Shape.cast(builder.Shape())
    if len(group.Solids()) != 4:
        raise ValueError("分区实体数不是 4")
    return whole, group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="尚不存在的输出目录")
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=False)
    whole, group = build()
    whole.exportStep(str(output / "whole.step"))
    if not group.exportBrep(str(output / "candidate.brep")):
        raise RuntimeError("分区 BREP 写出失败")
    print("已写出 whole.step 与 candidate.brep，须独立重读")
