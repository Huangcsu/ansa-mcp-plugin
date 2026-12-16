"""Original teaching geometry for C033. Units are millimetres. CadQuery 2.8."""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

Z = (0, 0, 1)

def pieces():
    web = cq.Solid.makeBox(10, 48, 68, (-10, -24, -34))
    wings = [cq.Solid.makeBox(34, 48, 9, (-44, -24, z)) for z in (-34, 25)]
    tongue = (cq.Workplane("XY", origin=(0, 0, -10)).moveTo(0,-18)
              .lineTo(38,-18).threePointArc((56,0),(38,18))
              .lineTo(0,18).close().extrude(20).val())
    # 内凹四分之一圆，弧心 (16,26)，肋厚 8。
    rib = (cq.Workplane("XZ", origin=(0,4,0)).moveTo(0,10).lineTo(16,10)
           .radiusArc((0,26),16).close().extrude(8).val())
    pad = cq.Solid.makeCylinder(11, 5, (38,0,10))
    return [web, *wings, tongue, rib, pad]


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
