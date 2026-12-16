"""Inspect one solid and a shared-topology STEP or BREP candidate. No ANSA access."""
import argparse
import json
import math
from itertools import combinations
from pathlib import Path

import cadquery as cq
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_Reader


def measure(shape):
    """Use the same adaptive integration for curved STEP and BREP faces."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props, 1e-10)
    value = props.Mass()
    if not math.isfinite(value):
        raise ValueError("体积积分没有返回有限数值")
    return value


def read(path, *, shared=False):
    if path.suffix.lower() == ".brep":
        return cq.Shape.importBrep(str(path))
    if path.suffix.lower() not in (".step", ".stp"):
        raise ValueError("需要 STEP 或 BREP")
    # Keep the standalone Skill in sync with cad_partition_worker.read_step.
    reader = STEPControl_Reader()
    setting = "read.step.nonmanifold"
    previous = Interface_Static.IVal_s(setting)
    if not Interface_Static.SetIVal_s(setting, int(shared)):
        raise RuntimeError("无法设置 STEP 共享拓扑读取模式")
    try:
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise ValueError(f"无法读取 STEP 文件 {path}")
        reader.SetSystemLengthUnit(1.0)
        if not reader.TransferRoots():
            raise ValueError(f"STEP 文件没有可转换的几何 {path}")
        return cq.Shape.cast(reader.OneShape())
    finally:
        Interface_Static.SetIVal_s(setting, previous)


def check_pairs(contacts, expected):
    """Check planned adjacency and optional patch counts, independent of graph connectivity."""
    plan = {}
    for token in expected:
        pair, sep, number = token.partition(":")
        ids = tuple(sorted(int(x) for x in pair.split("-")))
        if len(ids) != 2 or ids[0] < 1 or ids[0] == ids[1] or ids in plan:
            raise ValueError(f"无效或重复的块对 {token}")
        plan[ids] = int(number) if sep else None
        if sep and plan[ids] < 1:
            raise ValueError(f"面片数须为正整数 {token}")
    if plan.keys() != contacts.keys():
        raise ValueError(f"未找到 {plan.keys()-contacts.keys()}，计划漏列 {contacts.keys()-plan.keys()}")
    for pair, n in plan.items():
        if n is not None and n != len(contacts[pair]):
            raise ValueError(f"{pair} 预期 {n} 片，实际 {len(contacts[pair])} 片")


def inspect(whole, group, count, tolerance, expected=None):
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("相对容差须为正有限数")
    blocks = group.Solids()
    if len(whole.Solids()) != 1 or count < 2 or len(blocks) != count:
        raise ValueError(f"整件和候选实体数 {len(whole.Solids())}, {len(blocks)}，预期 1, {count}")
    for shape in (whole, group):
        if not shape.isValid() or any(not s.isValid() or measure(s) <= 0 for s in shape.Solids()):
            raise ValueError("存在无效几何或非正体积")
        if set(shape.Faces()) != {f for s in shape.Solids() for f in s.Faces()}:
            raise ValueError("有面未归属闭合实体")
    src = whole.Solids()[0]
    volume = measure(src)
    budget = tolerance * volume
    owners, parts = {}, []
    for i, solid in enumerate(blocks, 1):
        parts.append(dict(id=i, center=solid.Center().toTuple(), volume=measure(solid)))
        for face in solid.Faces():
            owners.setdefault(face, []).append(i)
    contacts = {}
    for face, ids in owners.items():
        if len(ids) > 2:
            raise ValueError("存在超过两方共用的面")
        if len(ids) == 2:
            contacts.setdefault(tuple(ids), []).append(dict(area=face.Area(), surface=face.geomType()))
    reached = {1}
    for _ in blocks:
        for pair in contacts:
            if reached.intersection(pair):
                reached.update(pair)
    if len(reached) != count:
        raise ValueError(f"共享面图不连通。实际相邻对 {list(contacts)}，检查交换格式与面身份")
    if expected is not None:
        check_pairs(contacts, expected)
    delta = abs(sum(p["volume"] for p in parts) - volume)
    if delta > budget:
        raise ValueError(f"总体积差 {delta} 超过 {budget}")
    overlap = sum(abs(measure(a.intersect(b))) for a, b in combinations(blocks, 2))
    outside = sum(abs(measure(s.cut(src))) for s in blocks)
    missing = measure(src.cut(*blocks))
    if not all(math.isfinite(v) and abs(v) <= budget for v in (overlap, outside, missing)):
        raise ValueError(f"检查重叠、越界、缺失体积 {overlap}, {outside}, {missing}，预算 {budget}")
    return dict(pair_count=len(contacts), patch_count=sum(map(len, contacts.values())),
                plan_checked=expected is not None,
                volume=volume, budget=budget, delta=delta, overlap=overlap, outside=outside,
                missing=missing, blocks=parts, interfaces=[dict(pair=k, patches=v) for k,v in contacts.items()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("whole", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--blocks", type=int, required=True)
    parser.add_argument("--rel", type=float, required=True)
    parser.add_argument("--pairs", nargs="+", help="全部预期相邻块对，冒号后可指定共享面片数，例如 1-2:2 2-3")
    options = parser.parse_args()
    result = inspect(read(options.whole), read(options.candidate, shared=True),
                     options.blocks, options.rel, options.pairs)
    print(json.dumps(result, indent=2, allow_nan=False))
