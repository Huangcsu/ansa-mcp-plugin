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
    # XY 平面上由筒座、收腰带和两侧耳组成连续底板。
    plate = (cq.Workplane("XY").moveTo(-15,0).threePointArc((0,-15),(15,0))
             .lineTo(15,12).radiusArc((27,24),12).lineTo(29,24)
             .threePointArc((42,37),(29,50)).lineTo(-29,50)
             .threePointArc((-42,37),(-29,24)).lineTo(-27,24)
             .radiusArc((-15,12),12).close().extrude(6).val())
    for x,y,rad in [(0,0,9),(-29,37,4),(29,37,4)]:
        plate = plate.cut(cyl(rad,6,(x,y,0)))
    post = cyl(15,40,(0,0,6)).cut(cyl(9,40,(0,0,6)),cyl(4,24,(0,-24,24),Y))
    pipe = cyl(7,16,(0,-25,24),Y).cut(cyl(4,16,(0,-25,24),Y),cyl(15,50,(0,0,0)))
    rib = (cq.Workplane("YZ",origin=(-2,0,0)).polyline([(12,6),(12,42),(46,6)])
           .close().extrude(4).val().cut(cyl(15,50,(0,0,0))))
    return [plate,post,pipe,rib] + [cyl(10,3,(x,37,6)).cut(cyl(4,3,(x,37,6)))
                                  for x in (-29,29)]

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
