#!/usr/bin/env python3
"""Generate a rerunnable CAD partition review example."""

import argparse, hashlib, json, os, shutil, sys, tempfile
from pathlib import Path
from textwrap import dedent

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = REPOSITORY_ROOT / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from ansa_mcp_plugin.mcp.cad_partition import _run  # noqa: E402

OUTPUT_NAMES = ("source.step", "partition.step", "cad-export.json", "plan.yaml")
LEFT_X, LEFT_INTERFACE_X, RIGHT_INTERFACE_X, RIGHT_X = -45.0, -15.0, 15.0, 45.0
HEIGHT, OUTER_Y, NECK_Y, HOLE_X, HOLE_RADIUS = 36.0, 30.0, 12.0, -30.0, 7.5
CUTS = [
    {"kind": "plane", "origin": [LEFT_INTERFACE_X, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
    {"kind": "plane", "origin": [RIGHT_INTERFACE_X, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_new(path, text, created):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        created.append(path)
        stream.write(text)


def successful(result, status):
    value = result.structuredContent
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise RuntimeError(f"CAD call failed: {value}")
    if value.get("status") != status:
        raise RuntimeError(f"CAD call returned {value.get('status')!r}, expected {status!r}")
    return value


def make_source(path):
    import cadquery as cq

    points = [
        (LEFT_X, -OUTER_Y),
        (LEFT_INTERFACE_X, -OUTER_Y),
        (LEFT_INTERFACE_X, -NECK_Y),
        (RIGHT_INTERFACE_X, -NECK_Y),
        (RIGHT_INTERFACE_X, -OUTER_Y),
        (RIGHT_X, -OUTER_Y),
        (RIGHT_X, OUTER_Y),
        (RIGHT_INTERFACE_X, OUTER_Y),
        (RIGHT_INTERFACE_X, NECK_Y),
        (LEFT_INTERFACE_X, NECK_Y),
        (LEFT_INTERFACE_X, OUTER_Y),
        (LEFT_X, OUTER_Y),
    ]
    body = cq.Workplane("XY").polyline(points).close().extrude(HEIGHT, both=False)
    hole = (
        cq.Workplane("XY")
        .workplane(offset=-1.0)
        .moveTo(HOLE_X, 0.0)
        .circle(HOLE_RADIUS)
        .extrude(HEIGHT + 2.0, both=False)
    )
    shape = body.cut(hole).clean()
    if len(shape.solids().vals()) != 1 or not shape.val().isValid():
        raise RuntimeError("CadQuery did not produce one valid source solid")
    cq.exporters.export(shape, str(path))


def run_partition(action, source, output=None, expected_plan_sha256=None):
    request = {
        "action": action,
        "cuts": CUTS,
        "fuzzy_tolerance_mm": 0.0,
        "relative_volume_tolerance": 1e-6,
    }
    if expected_plan_sha256:
        request["expected_plan_sha256"] = expected_plan_sha256
    result = _run(Path(sys.executable).resolve(), source, output, request)
    return successful(result, "previewed" if action == "preview" else "exported")


def verify_artifact(content, partition_path):
    artifacts = [
        row for row in content.get("artifacts") or [] if row.get("kind") == "partitioned_step"
    ]
    if len(artifacts) != 1:
        raise RuntimeError("export must contain one partitioned_step artifact")
    artifact = artifacts[0]
    if Path(artifact["path"]).resolve() != partition_path.resolve():
        raise RuntimeError("receipt artifact path differs from partition.step")
    if artifact["sha256"] != sha256(partition_path):
        raise RuntimeError("receipt artifact SHA-256 differs from partition.step")


def plan_text(cad_block_ids, plan_sha256):
    b01, b02, b03 = cad_block_ids
    return dedent(
        f"""\
        schema_version: 1
        plan_revision: 1
        blocks:
          - {{block_id: B01, cad_block_id: {b01}, label: "带孔端", sweep_direction: [0, 0, 1]}}
          - {{block_id: B02, cad_block_id: {b02}, label: "收窄段", sweep_direction: [0, 0, 1]}}
          - {{block_id: B03, cad_block_id: {b03}, label: "直段", sweep_direction: [0, 0, 1]}}
        interfaces:
          - {{interface_id: IF-01, blocks: [B01, B02]}}
          - {{interface_id: IF-02, blocks: [B02, B03]}}
        review: {{
          title: "通孔收窄座", question: "确认 IF-01 两侧共用 Z 向分段，是否保留该切面？",
          reason: "保留左侧完整孔周，把截面收窄集中在 B02。IF-01 两侧拟采用一致的 Z 向分段。",
          units: mm, source_step: source.step, partition_step: partition.step,
          export_receipt: cad-export.json, plan_sha256: "{plan_sha256}",
          first_trial: [B01, B02], key_interfaces: [IF-01], camera: [3, -5, 4],
          section: {{label: A-A, origin: [0, 0, 0], normal: [0, -1, 0], u: [1, 0, 0]}}
        }}
        """
    )


def generate(directory):
    directory = directory.expanduser().resolve()
    if directory.exists() and not directory.is_dir():
        raise FileExistsError(f"not a directory: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    targets = {name: directory / name for name in OUTPUT_NAMES}
    existing = [name for name, path in targets.items() if path.exists() or path.is_symlink()]
    if existing:
        raise FileExistsError("refusing to overwrite: " + ", ".join(existing))
    created = []
    descriptor, temporary_name = tempfile.mkstemp(prefix=".source-", suffix=".step", dir=directory)
    os.close(descriptor)
    temporary_source = Path(temporary_name)
    try:
        make_source(temporary_source)
        partition_path = targets["partition.step"]
        preview = run_partition("preview", temporary_source)
        export = run_partition(
            "export", temporary_source, partition_path, preview["data"]["plan_sha256"]
        )
        created.append(partition_path)
        blocks = sorted(export["data"]["blocks"], key=lambda row: row["center_mm"][0])
        if len(blocks) != 3:
            raise RuntimeError(f"expected 3 exported blocks, found {len(blocks)}")
        readback = export["data"].get("step_readback") or {}
        if readback.get("shared_topology_verified") is not True:
            raise RuntimeError("exported STEP shared topology was not verified")
        verify_artifact(export, partition_path)
        with temporary_source.open("rb") as source_stream:
            with targets["source.step"].open("xb") as target_stream:
                created.append(targets["source.step"])
                shutil.copyfileobj(source_stream, target_stream)
        write_new(
            targets["cad-export.json"],
            json.dumps(export, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            created,
        )
        write_new(
            targets["plan.yaml"],
            plan_text([row["block_id"] for row in blocks], export["data"]["plan_sha256"]),
            created,
        )
        return directory, targets, export["data"]["plan_sha256"]
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    finally:
        temporary_source.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    try:
        directory, targets, fingerprint = generate(args.directory)
    except (FileExistsError, RuntimeError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"directory: {directory}\n" + "\n".join(map(str, targets.values())),
        f"plan_sha256: {fingerprint}",
        sep="\n",
    )


if __name__ == "__main__":
    raise SystemExit(main())
