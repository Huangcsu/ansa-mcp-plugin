"""C002 原创教学几何，单位 mm。尺寸为案例设计假设。需要 CadQuery 2.8。"""
import argparse
from pathlib import Path

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder


X, Z = (1, 0, 0), (0, 0, 1)

MAIN_RADIUS = 25
MAIN_START = -40
RIB_START = -30
RIB_END = 28
SHOULDER_X = 40
SHOULDER_BAND_LENGTH = 8
SHOULDER_BAND_START = SHOULDER_X - SHOULDER_BAND_LENGTH
STEM_RADIUS = 16
STEM_END = 76
RIB_HALF_WIDTH = 6
RIB_BOTTOM = 16
RIB_TOP = 32


def cylinder(radius, length, start, axis=Z):
    return cq.Solid.makeCylinder(radius, length, start, axis)


def rib():
    return cq.Solid.makeBox(
        RIB_END - RIB_START,
        2 * RIB_HALF_WIDTH,
        RIB_TOP - RIB_BOTTOM,
        (RIB_START, -RIB_HALF_WIDTH, RIB_BOTTOM),
    )


def pieces():
    # 左切面与凸条起端面重合；右切面留在条终端后，使终端转向位于第 2 域内。
    left_barrel = cylinder(
        MAIN_RADIUS, RIB_START - MAIN_START, (MAIN_START, 0, 0), X
    )
    ribbed_barrel = cylinder(
        MAIN_RADIUS, SHOULDER_BAND_START - RIB_START, (RIB_START, 0, 0), X
    ).fuse(rib()).clean()
    shoulder = cylinder(
        MAIN_RADIUS, SHOULDER_BAND_LENGTH, (SHOULDER_BAND_START, 0, 0), X
    )
    stem = cylinder(
        STEM_RADIUS, STEM_END - SHOULDER_X, (SHOULDER_X, 0, 0), X
    )
    return [left_barrel, ribbed_barrel, shoulder, stem]


def build():
    parts = pieces()
    if not RIB_START < RIB_END < SHOULDER_BAND_START < SHOULDER_X < STEM_END:
        raise ValueError("凸条端头、轴肩切面和零件端部顺序错误")
    if abs(parts[0].BoundingBox().xmax - RIB_START) > 1e-9:
        raise ValueError("左直筒应止于凸条起端切面")
    if abs(parts[1].BoundingBox().xmax - SHOULDER_BAND_START) > 1e-9:
        raise ValueError("含凸条主筒域应止于轴肩环带切面")
    if abs(parts[2].BoundingBox().xmax - SHOULDER_X) > 1e-9:
        raise ValueError("轴肩环带应止于小径段根部")
    if any(len(part.Solids()) != 1 or not part.isValid() for part in parts):
        raise ValueError("检查单域的闭合性、实体数和正体积")
    solids = [part.Solids()[0] for part in parts]

    # 整件由同一组基本特征独立并集，供 STEP 与分区 BREP 交叉核对。
    main = cylinder(MAIN_RADIUS, SHOULDER_X - MAIN_START, (MAIN_START, 0, 0), X)
    stem = cylinder(STEM_RADIUS, STEM_END - SHOULDER_X, (SHOULDER_X, 0, 0), X)
    whole = main.fuse(stem, rib()).clean()

    builder = BOPAlgo_Builder()
    for solid in solids:
        builder.AddArgument(solid.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.HasWarnings():
        raise RuntimeError("构造分区共享拓扑时出现内核告警")
    group = cq.Shape.cast(builder.Shape())

    if not whole.isValid() or len(whole.Solids()) != 1:
        raise ValueError("整件须为 1 个有效实体")
    if not group.isValid() or len(group.Solids()) != 4:
        raise ValueError("候选分区须为 4 个有效实体")
    return whole, group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="尚不存在的输出目录")
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=False)

    model, candidate = build()
    model.exportStep(str(output / "whole.step"))
    if not candidate.exportBrep(str(output / "candidate.brep")):
        raise RuntimeError("BREP 写出失败")
    print("已写出 whole.step 与 candidate.brep，须独立重读核对")
