"""Expose external STEP partition and read-only symmetry checks without ANSA tasks."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field

from .schemas import ToolError, ToolResult

_WORKER = Path(__file__).resolve().parents[1] / "cad_partition_worker.py"
_TIMEOUT_SECONDS = 120
_STEP_SUFFIXES = {".step", ".stp"}
Scalar = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Point = tuple[Scalar, Scalar, Scalar]


class Plane(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["plane"]
    origin: Point
    normal: Point


class Sheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["sheet"]
    corners: tuple[Point, Point, Point, Point]


Cut = Annotated[Plane | Sheet, Field(discriminator="kind")]


class MirrorCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mirror"]
    origin: Point
    normal: Point


class RotationCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["rotation"]
    origin: Point
    axis: Point
    angle_deg: Scalar


SymmetryCandidate = Annotated[
    MirrorCandidate | RotationCandidate, Field(discriminator="kind")
]


def _step_path(value, label):
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in _STEP_SUFFIXES:
        raise ValueError(f"{label} must be an absolute .step or .stp path")
    return path


def _failure(code, message):
    return ToolResult(ok=False, status="failed", error=ToolError(code=code, message=message)).as_mcp()


def _review_plan(report, source, output, receipt):
    # CAD reports one record per patch; the review template uses one ID per pair.
    pairs = sorted({tuple(sorted(row["blocks"])) for row in report["interfaces"]})
    return {
        "plan_revision": 1,
        "blocks": [
            {"block_id": f"B{row['block_id']:02d}", "cad_block_id": row["block_id"],
             "label": None, "sweep_direction": None, "center_mm": row["center_mm"],
             "volume_mm3": row["volume_mm3"]}
            for row in report["blocks"]
        ],
        "interfaces": [
            {"interface_id": f"IF-{index:02d}", "blocks": [f"B{i:02d}" for i in pair]}
            for index, pair in enumerate(pairs, 1)
        ],
        "review": {
            "source_step": str(source), "partition_step": output.name,
            "export_receipt": receipt.name, "plan_sha256": report["plan_sha256"],
            "title": None, "question": None, "reason": None, "first_trial": [],
            "key_interfaces": [], "camera": None,
            "section": {"label": "A-A", "origin": None, "normal": None, "u": None},
        },
    }


def _publish(staged, destination):
    if os.name == "nt":
        staged.rename(destination)
    else:
        os.link(staged, destination)


def _run(cad_python, source, output, request, prepare_review=False):
    operation = "SYMMETRY" if request.get("action") == "symmetry" else "PARTITION"

    def code(name):
        if operation == "SYMMETRY":
            return f"CAD_SYMMETRY_{name}"
        if name == "OUTPUT_EXISTS":
            return "CAD_OUTPUT_EXISTS"
        if name == "WORKER_FAILED":
            return "CAD_WORKER_FAILED"
        return f"CAD_PARTITION_{name}"

    if not cad_python.is_absolute() or not cad_python.is_file():
        return _failure("CAD_KERNEL_UNAVAILABLE", "Set --cad-python to an absolute Python executable with CadQuery and OCP")
    extras = []
    if prepare_review:
        extras = [output.with_suffix(".plan.yaml"), output.with_suffix(".export.json")]
    if output is not None and any(p.exists() or p.is_symlink() for p in [output, *extras]):
        return _failure(code("OUTPUT_EXISTS"), "Choose unused STEP and review output paths")
    try:
        with TemporaryDirectory(prefix="ansa-cad-", dir=output.parent if output else None) as temp:
            work = Path(temp)
            shutil.copyfile(source, work / "source.step")
            completed = subprocess.run(
                [str(cad_python), "-I", "-B", "-X", "utf8", str(_WORKER)],
                input=json.dumps(request, allow_nan=False), encoding="utf-8", cwd=work,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
            )
            response = work / "response.json"
            if completed.returncode != 0 or not response.is_file():
                return _failure(
                    code("WORKER_FAILED"),
                    f"External CAD worker exited with code {completed.returncode}",
                )
            payload = json.loads(response.read_text(encoding="utf-8"))
            if "error" in payload:
                return _failure(payload["error"]["code"], payload["error"]["message"])

            report = payload["data"]
            if request["action"] == "symmetry":
                warnings = [
                    "只读 OpenCascade 形体匹配已完成；结果不覆盖材料、连接、载荷、边界条件、切分、复制或 ANSA MapBlock 适用性。"
                ]
                return ToolResult(ok=True, status="checked", data=report, warnings=warnings).as_mcp()
            warnings = ["CAD checks completed in OpenCascade. Verify shared faces and MapBlock suitability in ANSA."]
            if output is None:
                return ToolResult(ok=True, status="previewed", data=report, warnings=warnings).as_mcp()

            staged_step = work / "partition.step"
            with staged_step.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            artifact = {"kind": "partitioned_step", "path": str(output), "sha256": digest}
            result = ToolResult(ok=True, status="exported", data=report, artifacts=[artifact], warnings=warnings)
            if extras:
                plan, receipt = extras
                result.artifacts.extend([{"kind": "review_plan_draft", "path": str(plan)},
                                         {"kind": "export_receipt", "path": str(receipt)}])
                draft = _review_plan(report, source, output, receipt)
                # JSON is also YAML. Keep PyYAML and rendering dependencies outside the server.
                for path, value in zip(extras, (draft, result.as_mcp().structuredContent)):
                    (work / path.name).write_text(
                        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
            _publish(staged_step, output)
            for index, path in enumerate(extras):
                try:
                    _publish(work / path.name, path)
                except OSError as exc:
                    # Preserve the successful STEP and never claim unpublished files.
                    result.artifacts = result.artifacts[:1 + index]
                    result.warnings.append(f"STEP exported; review files incomplete at {path}: {exc}")
                    break
            return result.as_mcp()
    except FileExistsError:
        return _failure(code("OUTPUT_EXISTS"), "Choose a new STEP output path")
    except subprocess.TimeoutExpired:
        return _failure(
            code("TIMEOUT"),
            f"External CAD worker exceeded {_TIMEOUT_SECONDS} seconds",
        )
    except (OSError, ValueError) as exc:
        return _failure(code("FAILED"), str(exc))


def register(server, cad_python=None):
    python = Path(cad_python or sys.executable)

    @server.tool(structured_output=True)
    async def ansa_cad_partition(
        action: Literal["preview", "export", "symmetry"],
        source_path: Annotated[str, Field(min_length=1)],
        cuts: Annotated[list[Cut], Field(min_length=1, max_length=32)] | None = None,
        symmetry_candidates: Annotated[
            list[SymmetryCandidate], Field(min_length=1, max_length=16)
        ] | None = None,
        discover_symmetry: Annotated[bool, Field(strict=True)] = True,
        linear_tolerance_mm: Annotated[Scalar, Field(gt=0)] = 1e-3,
        axis_angle_tolerance_deg: Annotated[Scalar, Field(gt=0, lt=45)] = 1.0,
        output_path: Annotated[str, Field(min_length=1)] | None = None,
        expected_plan_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None,
        fuzzy_tolerance_mm: Annotated[Scalar, Field(ge=0)] = 0.0,
        relative_volume_tolerance: Annotated[Scalar, Field(gt=0, lt=1)] = 1e-6,
        prepare_review: Annotated[bool, Field(strict=True)] = False,
    ) -> Annotated[CallToolResult, ToolResult]:
        """用 CadQuery/OpenCascade 对单一 STEP 实体做外部分块或只读对称性预检。

        preview 在临时副本试切，返回体块、共享面、短边小面及 plan_sha256。
        export 使用相同输入、预览指纹和绝对新 STEP 路径，重读共享拓扑后发布。
        评审时 export 加 prepare_review=true，按 artifacts 取同名 .export.json 回执和
        .plan.yaml 草稿。补全工程选择后按 ansa-partition-review 出图，不自动审批。
        plane 指定原点和非零法向，sheet 指定按周界排序的四个共面角点，单位为 mm。
        symmetry 只读验证显式镜面/旋转候选，并可补充有限的 x/y/z 与几何轴候选；
        自动旋转只检查 180°，显式候选可指定任意非整周角度。
        结论来自变换后闭合实体的双向 OpenCascade 体积差分，容差为
        linear_tolerance_mm 和 relative_volume_tolerance；包围盒只作诊断。
        不自动切分、复制或导出，也不核实材料、连接、载荷、边界条件或 MapBlock。
        在独立 Python 进程执行。导入 ANSA 后需独立核对公共面及 Map 可行性。
        """
        try:
            source = _step_path(source_path, "source_path")
            if not source.is_file():
                raise ValueError("source_path must name an existing STEP file")
            output = None
            if prepare_review and action != "export":
                raise ValueError("prepare_review is only used by export")
            if action == "symmetry":
                if cuts is not None:
                    raise ValueError("cuts is only used by preview and export")
                if output_path is not None or expected_plan_sha256 is not None:
                    raise ValueError("symmetry is read-only and does not accept output_path or expected_plan_sha256")
                if not discover_symmetry and not symmetry_candidates:
                    raise ValueError("symmetry requires explicit candidates or discover_symmetry=true")
                for candidate in symmetry_candidates or []:
                    if isinstance(candidate, MirrorCandidate) and not any(candidate.normal):
                        raise ValueError("Every mirror candidate requires a nonzero normal")
                    if isinstance(candidate, RotationCandidate):
                        if not any(candidate.axis):
                            raise ValueError("Every rotation candidate requires a nonzero axis")
                        if candidate.angle_deg % 360.0 == 0:
                            raise ValueError("Rotation angle_deg must not be a full-turn no-op")
            elif cuts is None:
                raise ValueError(f"{action} requires one or more cuts")
            elif symmetry_candidates is not None:
                raise ValueError("symmetry_candidates is only used by symmetry")
            elif any(isinstance(cut, Plane) and not any(cut.normal) for cut in cuts):
                raise ValueError("Every cutting plane requires a nonzero normal")
            if action == "export":
                if output_path is None or expected_plan_sha256 is None:
                    raise ValueError("export requires output_path and expected_plan_sha256")
                output = _step_path(output_path, "output_path")
                if not output.parent.is_dir():
                    raise ValueError("output_path must be in an existing directory")
            elif action != "symmetry" and (output_path is not None or expected_plan_sha256 is not None):
                raise ValueError("output_path and expected_plan_sha256 are only used by export")
        except (OSError, ValueError) as exc:
            code = "CAD_SYMMETRY_INPUT" if action == "symmetry" else "CAD_PARTITION_INPUT"
            return _failure(code, str(exc))
        request = {
            "action": action,
            "cuts": [cut.model_dump(mode="json") for cut in cuts] if cuts is not None else None,
            "symmetry_candidates": (
                [candidate.model_dump(mode="json") for candidate in symmetry_candidates]
                if symmetry_candidates is not None else None
            ),
            "discover_symmetry": discover_symmetry,
            "linear_tolerance_mm": linear_tolerance_mm,
            "axis_angle_tolerance_deg": axis_angle_tolerance_deg,
            "expected_plan_sha256": expected_plan_sha256,
            "fuzzy_tolerance_mm": fuzzy_tolerance_mm,
            "relative_volume_tolerance": relative_volume_tolerance,
        }
        return await asyncio.to_thread(_run, python, source, output, request, prepare_review)
