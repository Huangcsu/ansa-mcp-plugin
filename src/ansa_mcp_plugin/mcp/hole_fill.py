"""MCP contract for filling recognized round internal holes."""

from pathlib import Path
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, Field

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


OperationId = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
PartId = Annotated[int, Field(strict=True, ge=1)]
FeatureId = Annotated[int, Field(strict=True, ge=1)]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]
MaxDiameter = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
ExpectedPlanSha256 = Annotated[
    str,
    Field(strict=True, pattern=r"^[0-9a-f]{64}$"),
]


def _unique_part_ids(value):
    if len(set(value)) != len(value):
        raise ValueError("part_ids must not contain duplicates")
    return value


def _unique_feature_ids(value):
    if len(set(value)) != len(value):
        raise ValueError("exclude_feature_ids must not contain duplicates")
    return value


def _absolute_ansa_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.casefold() != ".ansa":
        raise ValueError("backup_path must be an absolute .ansa path")
    return value


PartIds = Annotated[
    list[PartId],
    Field(strict=True, min_length=1, max_length=100),
    AfterValidator(_unique_part_ids),
]
ExcludeFeatureIds = Annotated[
    list[FeatureId],
    Field(strict=True, max_length=100),
    AfterValidator(_unique_feature_ids),
]
BackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
    AfterValidator(_absolute_ansa_path),
]


def register(server, submit):
    def reject(message, operation_id, expected_target, expected_model):
        return ToolResult(
            ok=False,
            status="failed",
            operation_id=operation_id,
            target=expected_target,
            model=expected_model.model_dump(mode="json"),
            error=ToolError(code="HOLE_FILL_REJECTED", message=message),
        ).as_mcp()

    @server.tool(name="ansa_hole_fill", structured_output=True)
    def ansa_hole_fill(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        part_ids: PartIds,
        max_diameter: MaxDiameter,
        action: Literal["plan", "apply"] = "plan",
        exclude_feature_ids: ExcludeFeatureIds | None = None,
        ttl_seconds: TTL = 300,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
    ) -> Annotated[CallToolResult, ToolResult]:
        """填充已识别的 ANSA 原生 HOLE 2D Round 内部孔。

        part_ids 为 1–100 个唯一 ANSAPART ID；max_diameter 是模型长度单位下的
        正有限阈值，只处理原生 Diam./Size 严格小于该值的未网格内部孔。连接孔、
        邻近孔和已有填孔处理标记的孔会跳过。exclude_feature_ids 可选，最多 100
        个唯一 HOLE 2D Feature ID。plan 为默认只读计划，拒绝 expected_plan_sha256
        和 backup_path；apply 必须携带该计划 SHA 与新的绝对 .ansa 备份路径。

        填孔只执行 HOLE 2D 拓扑填充，不生成 FE；提交成功不等于填孔成功，须以
        独立回读的目标孔、邻接边和 FE 范围决定结果。本工具不调用或配置 Batch
        Mesh。超时或断线后先查询原 operation_id，不更换键重放。
        """
        common = {
            "deck": deck,
            "part_ids": part_ids,
            "max_diameter": max_diameter,
        }
        if exclude_feature_ids is not None:
            common["exclude_feature_ids"] = exclude_feature_ids

        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject(
                    "plan does not accept expected_plan_sha256 or backup_path",
                    operation_id,
                    expected_target,
                    expected_model,
                )
            return submit(
                "hole_fill_plan",
                common,
                operation_id,
                expected_target,
                expected_model,
                ttl_seconds,
            )

        if expected_plan_sha256 is None or backup_path is None:
            return reject(
                "apply requires expected_plan_sha256 and backup_path",
                operation_id,
                expected_target,
                expected_model,
            )
        return submit(
            "hole_fill_apply",
            {
                **common,
                "expected_plan_sha256": expected_plan_sha256,
                "backup_path": backup_path,
            },
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    _forbid_extra_arguments(server, "ansa_hole_fill")


__all__ = ["register"]
