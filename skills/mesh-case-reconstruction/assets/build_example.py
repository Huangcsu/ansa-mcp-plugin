"""台阶通孔教学算例。单位 mm。修改几何后请同步修改独立预期和检查。"""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder

L, W, H = 60, 40, 15
Z = 10
R1, R2 = 6, 10


def slab(z, height, radius):
    return (cq.Workplane("XY", origin=(0, 0, z)).rect(L, W)
            .circle(radius).extrude(height).val())


def build():
    # 从设计意图独立建立整件，避免用错误分区的并集反过来证明分区正确。
    whole = slab(0, H, R1).cut(cq.Solid.makeCylinder(R2, H-Z, (0, 0, Z)))
    parts = [slab(0, Z, R1), slab(Z, H-Z, R2)]
    builder = BOPAlgo_Builder()
    for part in parts:
        builder.AddArgument(part.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("共享拓扑构造出现错误或警告")
    return whole, cq.Shape.cast(builder.Shape())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    whole, group = build()
    whole.exportStep(str(out / "whole.step"))
    if not group.exportBrep(str(out / "candidate.brep")):
        raise RuntimeError("BREP 写出失败")
    print("已写出候选，仍需独立重读")
