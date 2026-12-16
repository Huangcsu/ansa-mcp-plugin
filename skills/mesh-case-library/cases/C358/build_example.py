"""原创教学几何，毫米。参数为案例设计值。CadQuery 2.8。"""
import argparse
import math
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)


def cyl(r, length, start, axis=Z):
    return cq.Solid.makeCylinder(r, length, start, axis)


def box(dx, dy, dz, corner):
    return cq.Solid.makeBox(dx, dy, dz, corner)


def pieces():
    # 底板、上下凸缘、两侧耳，主孔贯穿上下凸缘。
    outline = [(-30,-36), (30,-36), (40,-26), (40,16),
               (28,16), (28,32), (-28,32), (-28,16), (-40,16), (-40,-26)]
    plate = cq.Workplane("XY").polyline(outline).close().extrude(9).val()
    for x, y, radius in [(0,-6,12), (-28,-26,3), (28,-26,3)]:
        plate = plate.cut(cyl(radius, 9, (x,y,0)))
    for x, y in [(-25,-6),(25,-6),(0,-30),(0,18)]:
        plate = plate.cut(cyl(3,9,(x,y,0)), cyl(5,3,(x,y,6)))

    def ring(z,h,r):
        return cyl(r,h,(0,-6,z)).cut(cyl(12,h,(0,-6,z)))

    def ear(x, side):
        lug = (cq.Workplane("YZ", origin=(x,0,0)).moveTo(16,0).lineTo(48,0)
               .lineTo(48,33).threePointArc((32,49),(16,33)).close().extrude(12).val())
        return lug.cut(cyl(9,12,(x,32,33),X), cyl(12,3,(side,32,33),X))

    return [plate,ring(9,3,16),ring(-10,10,17),ear(-40,-40),ear(28,37)]

def build():
    parts = pieces()
    if any(len(s.Solids()) != 1 or not s.isValid() for s in parts):
        raise ValueError("检查单域的闭合性与实体数")
    solids = [s.Solids()[0] for s in parts]
    whole = solids[0].fuse(*solids[1:])
    builder = BOPAlgo_Builder()
    for s in solids:
        builder.AddArgument(s.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("构造共享拓扑时出现告警")
    group = cq.Shape.cast(builder.Shape())
    if not whole.isValid() or len(whole.Solids()) != 1 or len(group.Solids()) != len(parts):
        raise ValueError("整件或分区实体数不符")
    return whole, group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    model, candidate = build()
    model.exportStep(str(out / "whole.step"))
    if not candidate.exportBrep(str(out / "candidate.brep")):
        raise RuntimeError("BREP 写出失败")
    print("已写出，须另行重读核对共享面与体积")
