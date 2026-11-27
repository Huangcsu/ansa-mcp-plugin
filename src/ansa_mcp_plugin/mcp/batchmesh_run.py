"""MCP contract for controlled runs of one existing Batch Mesh Session."""

from pathlib import Path
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, Field

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


OperationId = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
SessionId = Annotated[int, Field(strict=True, ge=1)]
PartId = Annotated[int, Field(strict=True, ge=1)]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]
ExpectedPlanSha256 = Annotated[
    str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")
]


def _unique(value):
    if len(set(value)) != len(value):
        raise ValueError("part_ids must not contain duplicates")
    return value


def _absolute_ansa_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.casefold() != ".ansa":
        raise ValueError("backup_path must be an absolute .ansa path")
    return value


PartIds = Annotated[
    list[PartId],
    Field(strict=True, min_length=1, max_length=1000),
    AfterValidator(_unique),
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
            error=ToolError(code="BATCHMESH_RUN_REJECTED", message=message),
        ).as_mcp()

    @server.tool(name="ansa_batchmesh_run", structured_output=True)
    def ansa_batchmesh_run(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        session_id: SessionId,
        part_ids: PartIds,
        action: Literal["plan", "apply"],
        time_limit_minutes: Annotated[int, Field(strict=True, ge=1, le=60)],
        allow_target_topology_changes: Annotated[bool, Field(strict=True)] = False,
        allow_chamfer_sharpen: Annotated[bool, Field(strict=True)] = False,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """使用 ANSA 原生 Batch Mesh Session 为整 Part 的 CAD 面生成壳网格。

        part_ids 必须与 GetPartsFromSession 的真实 ANSAPART 成员完全一致；
        time_limit_minutes 严格为 1–60。plan 只读导出并绑定完整计划；apply
        必须提供 expected_plan_sha256 和新的绝对 .ansa 备份路径。只调用一次
        batchmesh.RunSession，不运行 all/scenario。返回 1/0/2/-1 均仅表示原生
        执行状态，不等于网格或质量通过；中止但真实生成 FE 时返回 partial。
        allow_target_topology_changes=false 时目标既有 CAD/Feature 必须不变；
        true 是已核实 Batch 内部拓扑行为的显式许可，将返回新增/删除/改变的目标
        entity refs，但组外、原 GRID/FE、Part Name/工程定义仍严格保护，且
        target_geometry_verified=false、geometry_status=not_verified。
        执行已配置的倒角 sharpen 还需 allow_chamfer_sharpen=true，两项许可均须
        用于 plan 和 apply。计划列出目标 Part 的候选倒角与其 FACE ID。
        """
        if allow_chamfer_sharpen and not allow_target_topology_changes:
            return reject(
                "allow_chamfer_sharpen requires allow_target_topology_changes=true",
                operation_id,
                expected_target,
                expected_model,
            )
        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject(
                    "plan does not accept expected_plan_sha256 or backup_path",
                    operation_id,
                    expected_target,
                    expected_model,
                )
            return submit(
                "batchmesh_run_plan",
                {
                    "deck": deck,
                    "session_id": session_id,
                    "part_ids": part_ids,
                    "time_limit_minutes": time_limit_minutes,
                    "allow_target_topology_changes": allow_target_topology_changes,
                    "allow_chamfer_sharpen": allow_chamfer_sharpen,
                },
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
            "batchmesh_run_apply",
            {
                "deck": deck,
                "session_id": session_id,
                "part_ids": part_ids,
                "time_limit_minutes": time_limit_minutes,
                "allow_target_topology_changes": allow_target_topology_changes,
                "allow_chamfer_sharpen": allow_chamfer_sharpen,
                "expected_plan_sha256": expected_plan_sha256,
                "backup_path": backup_path,
            },
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    _forbid_extra_arguments(server, "ansa_batchmesh_run")


__all__ = ["register"]
