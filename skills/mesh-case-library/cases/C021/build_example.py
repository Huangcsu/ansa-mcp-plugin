"""Original teaching geometry for C021. Units are millimetres. CadQuery 2.8."""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

Z = (0, 0, 1)

def pieces():
    # 沿 +X、+Y、−Z 依次转向。管心弯曲半径 30。
    inlet = (cq.Workplane("YZ", origin=(-46,0,0)).rect(50,50).extrude(8)
             .edges("|X").fillet(5).val())
    inlet = inlet.cut(cq.Solid.makeCylinder(9,10,(-47,0,0),(1,0,0)))
    for y in (-18,18):
        for z in (-18,18):
            inlet = inlet.cut(cq.Solid.makeCylinder(2.5,10,(-47,y,z),(1,0,0)))
    a = cq.Workplane("YZ", origin=(-38,0,0)).circle(13).circle(9).extrude(38).val()
    b = cq.Workplane("YZ").circle(13).circle(9).revolve(90,(30,0),(30,1)).val()
    c = cq.Workplane("XZ", origin=(30,30,0)).circle(13).circle(9).extrude(-42).val()
    d = (cq.Workplane("XZ", origin=(30,72,0)).transformed(rotate=(0,0,90)).circle(13).circle(9)
         .revolve(90,(-30,0),(-30,1)).val())
    e = cq.Workplane("XY", origin=(30,102,-30)).circle(13).circle(9).extrude(-26).val()
    outlet = (cq.Workplane("XY", origin=(30,102,-64)).slot2D(66,38).extrude(8).val()
              .cut(cq.Solid.makeCylinder(9,10,(30,102,-65))))
    for x in (6,54):
        outlet = outlet.cut(cq.Solid.makeCylinder(3,10,(x,102,-65)))
    return [inlet,a,b,c,d,e,outlet]


def build():
    parts = pieces()
    if any(len(s.Solids()) != 1 or not s.isValid() or s.Volume() <= 0 for s in parts):
        raise ValueError("Each teaching domain must be one valid positive solid")
    solids = [s.Solids()[0] for s in parts]
    whole = solids[0].fuse(*solids[1:])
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
