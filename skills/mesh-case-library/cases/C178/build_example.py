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
    # 两个径向孔轴均在 Z=0，凸台只在负 Y 侧。
    outer = cyl(24,24,(0,0,-12))
    boss = cyl(8,12,(0,-30,0),Y)
    whole = outer.fuse(boss).cut(cyl(14,24,(0,0,-12)),
                                 cyl(5,30,(0,-30,0),Y),cyl(7,24,(0,0,0),X)).clean()
    return [whole.intersect(box(60,64,12,(-30,-32,z))) for z in (-12,0)]

def build():
    parts = pieces()
    if any(len(s.Solids()) != 1 or not s.isValid() for s in parts):
        raise ValueError("检查单域的闭合性与实体数")
    solids = [s.Solids()[0] for s in parts]
    whole = solids[0].fuse(*solids[1:]).clean()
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
