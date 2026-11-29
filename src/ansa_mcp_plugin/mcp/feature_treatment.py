"""Controlled MCP entry for one native Feature Treatment."""

from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, Field

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


OperationId = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
PartId = Annotated[int, Field(strict=True, ge=1)]
FeatureId = Annotated[int, Field(strict=True, ge=1)]
ExpectedPlanSha256 = Annotated[
    str,
    Field(strict=True, pattern=r"^[0-9a-f]{64}$"),
]
BackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]


def _treatment_payload(value):
    if not value.strip():
        raise ValueError("Treatment payload must be nonempty")
    if "\n" in value or "\r" in value:
        raise ValueError("Treatment payload must not contain newline characters")
    if len(value.encode("utf-8")) > 16 * 1024:
        raise ValueError("Treatment exceeds the 16 KiB payload bound")
    return value


TreatmentPayload = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=16 * 1024),
    AfterValidator(_treatment_payload),
]


def register(server, submit):
    @server.tool(name="ansa_feature_treatment", structured_output=True)
    def ansa_feature_treatment(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        part_id: PartId,
        feature_type: Literal["HOLE 2D", "FILLET"],
        feature_id: FeatureId,
        treatment_hole_2d: TreatmentPayload | None = None,
        action: Literal["plan", "apply"] = "plan",
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
        treatment_fillet: TreatmentPayload | None = None,
        clear_treatment: Literal[True] | None = None,
    ) -> Annotated[CallToolResult, ToolResult]:
        """为单个原生 Feature 规划或提交自定义 Treatment。

        以显式 Part、类别和 Feature ID 定位。HOLE 2D Round 提供 treatment_hole_2d。
        单张未网格完整 FACE 宏的 FILLET 提供 treatment_fillet，限固定行数，
        关闭去特征、长度控制、自定义畸变和强制偶数行。仅提供对应的一个完整原生
        字符串，非空单行且 UTF-8 不超过 16 KiB。默认只读 plan，apply 需要计划 SHA
        和新备份路径。Round 孔的重复提交已验证可覆盖已有规则。

        Round 孔也可单独传 clear_treatment=true，清除实例覆盖，使后续 Batch
        使用适用的 Session 规则。清除与两个 Treatment 字符串互斥。
        固定调用 set_custom_treatment(..., apply_treatment=False)。成功提交返回
        submitted_unverified，完整实例参数仍无法直接读回。实际网格效果需在
        后续显式 Batch 任务中回读。超时或异常后先查询原 operation_id。
        """
        treatments = {
            name: value for name, value in (
                ("treatment_hole_2d", treatment_hole_2d),
                ("treatment_fillet", treatment_fillet),
            ) if value is not None
        }
        expected_field = "treatment_fillet" if feature_type == "FILLET" else "treatment_hole_2d"
        error = None
        if clear_treatment is not None and (feature_type != "HOLE 2D" or treatments):
            error = "clear_treatment requires HOLE 2D and cannot be combined with a Treatment string"
        elif clear_treatment is None and treatments.keys() != {expected_field}:
            error = f"{feature_type} requires only {expected_field}"
        elif action == "plan" and (expected_plan_sha256 is not None or backup_path is not None):
            error = "plan does not accept expected_plan_sha256 or backup_path"
        elif action == "apply" and (expected_plan_sha256 is None or backup_path is None):
            error = "apply requires expected_plan_sha256 and backup_path"
        if error is not None:
            return ToolResult(
                ok=False,
                status="failed",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(mode="json"),
                error=ToolError(
                    code="FEATURE_TREATMENT_REJECTED",
                    message=error,
                ),
            ).as_mcp()

        params = {
            "deck": deck,
            "part_id": part_id,
            "feature_type": feature_type,
            "feature_id": feature_id,
            **treatments,
        }
        if clear_treatment is True:
            params["clear_treatment"] = True
        if action == "plan":
            tool = "feature_treatment_plan"
        else:
            tool = "feature_treatment_apply"
            params.update(
                expected_plan_sha256=expected_plan_sha256,
                backup_path=backup_path,
            )
        return submit(
            tool,
            params,
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    _forbid_extra_arguments(server, "ansa_feature_treatment")


__all__ = ["register"]
