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
    # 三段轴与削平端。横孔均沿 Y 方向贯穿。
    flange = cyl(22,12,(0,0,0),X)
    shoulder = cyl(17,24,(12,0,0),X)
    shaft = cyl(11,22,(36,0,0),X).cut(cyl(3,22,(44,-11,0),Y))
    tip = cyl(11,18,(58,0,0),X).intersect(box(18,12,24,(58,-6,-12)))
    tip = tip.cut(cyl(3.5,12,(67,-6,0),Y))
    return [flange, shoulder, shaft, tip]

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
