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


def _session_name(value):
    if (
        not 1 <= len(value) <= 128
        or value != value.strip()
        or any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in value)
    ):
        raise ValueError(
            "name must contain 1-128 characters without edge whitespace or controls"
        )
    if value.casefold() == "default_session":
        raise ValueError("Default_Session is reserved for the native companion Session")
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


SessionName = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128),
    AfterValidator(_session_name),
]
TargetLength = Annotated[
    float,
    Field(strict=True, gt=0, allow_inf_nan=False),
]
TimeLimit = Annotated[int, Field(strict=True, ge=1, le=60)]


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
        allow_chamfer_split: Annotated[bool, Field(strict=True)] = False,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """使用原生 RunSession 执行既有命名 Batch Mesh Session。整 Part 初划使用 ansa_batchmesh_shell。

        part_ids 必须与 GetPartsFromSession 的真实 ANSAPART 成员完全一致；
        time_limit_minutes 严格为 1–60。plan 只读导出并绑定完整计划；apply
        必须提供 expected_plan_sha256 和新的绝对 .ansa 备份路径。只调用一次
        batchmesh.RunSession，不运行 all/scenario。返回 1/0/2/-1 均仅表示原生
        执行状态，不等于网格或质量通过；中止但真实生成 FE 时返回 partial。
        allow_target_topology_changes=false 时目标既有 CAD/Feature 必须不变；
        true 是已核实 Batch 内部拓扑行为的显式许可，将返回新增/删除/改变的目标
        entity refs，但组外、原 GRID/FE、Part Name/工程定义仍严格保护，且
        target_geometry_verified=false、geometry_status=not_verified。
        执行已配置的倒角 sharpen 或 split 分别还需 allow_chamfer_sharpen=true
        或 allow_chamfer_split=true；两个请求标志可同时出现，后端按各自实际配置
        检查授权。任一倒角授权为 true 时还须 allow_target_topology_changes=true，
        所有许可均须用于 plan 和 apply。计划列出目标 Part 的候选倒角与其 FACE ID。
        allow_chamfer_split=false 时不写入请求，以保持旧请求身份。
        """
        if allow_chamfer_sharpen and not allow_target_topology_changes:
            return reject(
                "allow_chamfer_sharpen requires allow_target_topology_changes=true",
                operation_id,
                expected_target,
                expected_model,
            )
        if allow_chamfer_split and not allow_target_topology_changes:
            return reject(
                "allow_chamfer_split requires allow_target_topology_changes=true",
                operation_id,
                expected_target,
                expected_model,
            )
        common = {
            "deck": deck,
            "session_id": session_id,
            "part_ids": part_ids,
            "time_limit_minutes": time_limit_minutes,
            "allow_target_topology_changes": allow_target_topology_changes,
            "allow_chamfer_sharpen": allow_chamfer_sharpen,
        }
        if allow_chamfer_split:
            common["allow_chamfer_split"] = True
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
            "batchmesh_run_apply",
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

    _forbid_extra_arguments(server, "ansa_batchmesh_run")


    @server.tool(name="ansa_batchmesh_shell", structured_output=True)
    def ansa_batchmesh_shell(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        action: Literal["plan", "apply"],
        name: SessionName,
        part_ids: PartIds,
        target_length: TargetLength,
        element_type: Literal["mixed", "quad", "tria"],
        time_limit_minutes: TimeLimit,
        allow_target_topology_changes: Annotated[bool, Field(strict=True)] = False,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """使用 plan/apply 完成整 Part 的原生 Batch Mesh 初始壳网格。

        part_ids 必须是 1–1000 个唯一、已识别、含 CAD FACE 且无既有 FE 的
        完整 ANSAPART 成员。工具拒绝同名 Session。目标 Part 可继续属于已有 Session，
        计划和回执通过 existing_sessions 记录原归属。apply 新建并只执行指定 Session。
        target_length 使用当前模型长度单位。
        element_type 仅接受小写 mixed、quad、tria，并映射为 ANSA 原生
        Mixed、Quad、Tria。time_limit_minutes 严格为 1–60。

        基础流程固定保留 Features、方向和已连接周界，关闭额外 Feature
        Treatment。plan 只读核对完整模型范围、Part、现有 Session/分组和基础
        参数，不创建 Session、不备份、不运行网格。apply 还需提供 plan 返回的
        expected_plan_sha256 和新的绝对 .ansa 备份路径。

        apply 在一个 ANSA 主线程任务内使用一次写前备份，依次调用
        GetNewSession、AddPartToSession、SetSessionParameters，并只执行一次
        batchmesh.RunSession。创建开始后失败会报告 possible_effects 和
        recovery_required，不会自动重放。allow_target_topology_changes=false
        时目标 CAD/Feature 必须不变。true 会允许并报告原生 Batch 的目标拓扑
        变化，组外实体、既有 FE、Part 名称、工程定义和网格配置仍严格保护。
        """
        common = {
            "deck": deck,
            "name": name,
            "part_ids": part_ids,
            "target_length": target_length,
            "element_type": element_type,
            "allow_target_topology_changes": allow_target_topology_changes,
            "time_limit_minutes": time_limit_minutes,
        }
        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return ToolResult(
                    ok=False,
                    status="failed",
                    operation_id=operation_id,
                    target=expected_target,
                    model=expected_model.model_dump(mode="json"),
                    error=ToolError(
                        code="BATCHMESH_SHELL_REJECTED",
                        message="plan does not accept expected_plan_sha256 or backup_path",
                    ),
                ).as_mcp()
            return submit(
                "batchmesh_shell_plan",
                common,
                operation_id,
                expected_target,
                expected_model,
                ttl_seconds,
            )
        if expected_plan_sha256 is None or backup_path is None:
            return ToolResult(
                ok=False,
                status="failed",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(mode="json"),
                error=ToolError(
                    code="BATCHMESH_SHELL_REJECTED",
                    message="apply requires expected_plan_sha256 and backup_path",
                ),
            ).as_mcp()
        return submit(
            "batchmesh_shell_apply",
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

    _forbid_extra_arguments(server, "ansa_batchmesh_shell")


__all__ = ["register"]
