"""Original teaching geometry for C044. Units are millimetres. CadQuery 2.8."""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

Z = (0, 0, 1)

def pieces():
    bore = cq.Solid.makeCylinder(14, 54, (0,0,-1))
    core = cq.Solid.makeCylinder(26, 10).cut(bore)
    neck = cq.Solid.makeCone(26, 19, 36, (0,0,10)).cut(bore)
    outer = cq.Solid.makeCylinder(46, 10).cut(cq.Solid.makeCylinder(26, 12, (0,0,-1)))
    quadrant = outer.intersect(cq.Solid.makeBox(50, 50, 10))
    notch = cq.Solid.makeCylinder(8, 12, (30,30,-1))
    part = quadrant.cut(notch).clean()
    return [core, *[part.rotate((0,0,0), Z, a) for a in (0,90,180,270)], neck]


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
