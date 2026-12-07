"""Expose external STEP partition without submitting an ANSA model task."""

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


def _step_path(value, label):
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in _STEP_SUFFIXES:
        raise ValueError(f"{label} must be an absolute .step or .stp path")
    return path


def _failure(code, message):
    return ToolResult(ok=False, status="failed", error=ToolError(code=code, message=message)).as_mcp()


def _run(cad_python, source, output, request):
    if not cad_python.is_absolute() or not cad_python.is_file():
        return _failure("CAD_KERNEL_UNAVAILABLE", "Set --cad-python to an absolute Python executable with CadQuery and OCP")
    if output is not None and (output.exists() or output.is_symlink()):
        return _failure("CAD_OUTPUT_EXISTS", "Choose a new STEP output path")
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
                return _failure("CAD_WORKER_FAILED", f"External CAD worker exited with code {completed.returncode}")
            payload = json.loads(response.read_text(encoding="utf-8"))
            if "error" in payload:
                return _failure(payload["error"]["code"], payload["error"]["message"])

            report = payload["data"]
            warnings = ["CAD checks completed in OpenCascade. Verify shared faces and MapBlock suitability in ANSA."]
            if output is None:
                return ToolResult(ok=True, status="previewed", data=report, warnings=warnings).as_mcp()

            staged_step = work / "partition.step"
            with staged_step.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            artifact = {"kind": "partitioned_step", "path": str(output), "sha256": digest}
            result = ToolResult(ok=True, status="exported", data=report, artifacts=[artifact], warnings=warnings).as_mcp()
            # Publish a complete file atomically and handle races without replacing another file.
            if os.name == "nt":
                staged_step.rename(output)
            else:
                os.link(staged_step, output)
            return result
    except FileExistsError:
        return _failure("CAD_OUTPUT_EXISTS", "Choose a new STEP output path")
    except subprocess.TimeoutExpired:
        return _failure("CAD_PARTITION_TIMEOUT", f"External CAD worker exceeded {_TIMEOUT_SECONDS} seconds")
    except (OSError, ValueError) as exc:
        return _failure("CAD_PARTITION_FAILED", str(exc))


def register(server, cad_python=None):
    python = Path(cad_python or sys.executable)

    @server.tool(structured_output=True)
    async def ansa_cad_partition(
        action: Literal["preview", "export"],
        source_path: Annotated[str, Field(min_length=1)],
        cuts: Annotated[list[Cut], Field(min_length=1, max_length=32)],
        output_path: Annotated[str, Field(min_length=1)] | None = None,
        expected_plan_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None,
        fuzzy_tolerance_mm: Annotated[Scalar, Field(ge=0)] = 0.0,
        relative_volume_tolerance: Annotated[Scalar, Field(gt=0, lt=1)] = 1e-6,
    ) -> Annotated[CallToolResult, ToolResult]:
        """用 CadQuery/OpenCascade 对单一 STEP 实体做外部几何分块。

        preview 在临时副本试切，返回体块、共享面、短边小面及 plan_sha256。
        export 使用相同输入、预览指纹和绝对新 STEP 路径，重读共享拓扑后发布。
        plane 指定原点和非零法向，sheet 指定按周界排序的四个共面角点，单位为 mm。
        在独立 Python 进程执行。导入 ANSA 后需独立核对公共面及 Map 可行性。
        """
        try:
            source = _step_path(source_path, "source_path")
            if not source.is_file():
                raise ValueError("source_path must name an existing STEP file")
            if any(isinstance(cut, Plane) and not any(cut.normal) for cut in cuts):
                raise ValueError("Every cutting plane requires a nonzero normal")
            output = None
            if action == "export":
                if output_path is None or expected_plan_sha256 is None:
                    raise ValueError("export requires output_path and expected_plan_sha256")
                output = _step_path(output_path, "output_path")
                if not output.parent.is_dir():
                    raise ValueError("output_path must be in an existing directory")
            elif output_path is not None or expected_plan_sha256 is not None:
                raise ValueError("output_path and expected_plan_sha256 are only used by export")
        except (OSError, ValueError) as exc:
            return _failure("CAD_PARTITION_INPUT", str(exc))
        request = {"action": action, "cuts": [cut.model_dump(mode="json") for cut in cuts],
                   "expected_plan_sha256": expected_plan_sha256, "fuzzy_tolerance_mm": fuzzy_tolerance_mm,
                   "relative_volume_tolerance": relative_volume_tolerance}
        return await asyncio.to_thread(_run, python, source, output, request)
