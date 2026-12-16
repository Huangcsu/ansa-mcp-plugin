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
    # 底板两孔，双耳沿 X 间隔。小凸耳中心距主孔斜向偏移。
    base = box(90, 44, 10, (-45, -22, 0))
    for x in (-33, 33):
        base = base.cut(cyl(5, 10, (x, 0, 0)), cyl(7, 3, (x, 0, 7)))

    def ear(x):
        plate = (cq.Workplane("YZ", origin=(x, 0, 0)).moveTo(-21, 10)
                 .threePointArc((-17, 12), (-15, 16))
                 .lineTo(0, 54).threePointArc((14, 59), (20, 45))
                 .lineTo(11, 10).close().extrude(8).val())
        # 低位管沿 Y，从斜壁前缘伸出。盲孔止于 Y=3。
        tab = cyl(4, 23, (x+4, -18, 33), Y)
        return plate.fuse(tab).clean().cut(cyl(6, 8, (x, 10, 48), X),
                                            cyl(2, 21, (x+4, -18, 33), Y))

    return [base, ear(-19), ear(11)]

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
