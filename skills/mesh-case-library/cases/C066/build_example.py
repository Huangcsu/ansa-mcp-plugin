"""Original teaching geometry for C066. Units are millimetres. CadQuery 2.8."""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

Z = (0, 0, 1)

def pieces():
    # 在局部槽轴坐标中构造，沿 X 布置。直喉连接半圆和扩口。
    slot = (cq.Workplane("XY", origin=(0, 0, 10))
            .moveTo(-20, -7).threePointArc((-27, 0), (-20, 7))
            .lineTo(-6, 7).lineTo(28, 19).lineTo(28, -19)
            .lineTo(-6, -7).close().extrude(14).val())
    # X=28 右侧留实体封边，避免扩口与外界连通。
    floor = cq.Solid.makeBox(88, 56, 10, (-44, -28, 0))
    foot = cq.Solid.makeBox(68, 56, 5, (-34, -28, -5))
    zones = [cq.Solid.makeBox(b-a, 56, 12, (a, -28, 10)).cut(slot).clean()
             for a,b in [(-44,-14), (-14,12), (12,44)]]
    return [floor, zones[0], *sorted(zones[1].Solids(), key=lambda s: s.Center().y), zones[2], foot]


def build():
    parts = pieces()
    if any(len(s.Solids()) != 1 or not s.isValid() or s.Volume() <= 0 for s in parts):
        raise ValueError("Each teaching domain must be one valid positive solid")
    solids = [s.Solids()[0] for s in parts]
    whole = solids[0].fuse(*solids[1:]).clean()
    builder = BOPAlgo_Builder()
    for solid in solids:
        builder.AddArgument(solid.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("Shared-topology construction reported errors or warnings")
    group = cq.Shape.cast(builder.Shape())
    if (not whole.isValid() or len(whole.Solids()) != 1
            or len(group.Solids()) != len(parts)
            or any(not solid.isValid() for solid in group.Solids())):
        raise ValueError("Whole or candidate solid count is inconsistent")
    return whole, group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    model, candidate = build()
    model.exportStep(str(out / "whole.step"))
    if not candidate.exportBrep(str(out / "candidate.brep")):
        raise RuntimeError("BREP export failed")
    print("Wrote whole.step and candidate.brep; inspect them independently.")
