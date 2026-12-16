"""Original teaching geometry for C073. Units are millimetres. CadQuery 2.8."""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

Z = (0, 0, 1)
ARM_Z, ARM_T = 8, 11


def cylinder(radius, height, start):
    return cq.Solid.makeCylinder(radius, height, start, Z)


def arm(end, angle, hole=None):
    # 先在局部坐标切穿，随后整体抬升。臂根按轮毂圆柱修剪。
    blank = cq.Solid.makeBox(end - 20, 26, ARM_T, (20, -13, 0))
    blank = blank.fuse(cylinder(13, ARM_T, (end, 0, 0))).clean()
    if hole:
        cutter = cylinder(hole, ARM_T + 2, (end, 0, -1))
    else:
        cutter = (cq.Workplane("XY", origin=(53, 0, -1))
                  .slot2D(30, 12).extrude(ARM_T + 2).val())
    part = blank.cut(cutter).cut(cylinder(30, ARM_T + 2, (0, 0, -1))).clean()
    return part.translate((0, 0, ARM_Z)).rotate((0, 0, 0), Z, angle)


def pieces():
    lower = cylinder(30, 21, (0, 0, 0))
    upper = cylinder(36, 21, (0, 0, 21))
    hub = (lower.fuse(upper).cut(cylinder(10, 44, (0, 0, -1)))
           .cut(cylinder(16, 15, (0, 0, 28))).clean())
    return [hub, arm(64, 0), arm(46, 120, 5), arm(46, -120, 8)]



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
