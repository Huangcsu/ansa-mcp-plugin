"""MCP schema for controlled recognition of explicit ANSA Part Features."""

from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ansa_mcp_shared.feature_recognition import (
    RecognitionInputKind,
    ModellingMode,
    RECOGNITION_OPTIONS,
    RecognizeFeatureType,
    validate_recognition_request,
)

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


OperationId = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
PartId = Annotated[int, Field(strict=True, ge=1)]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]
Offset = Annotated[int, Field(strict=True, ge=0)]
Limit = Annotated[int, Field(strict=True, ge=1, le=200)]


def _unique_values(value):
    if len(set(value)) != len(value):
        raise ValueError("values must not contain duplicates")
    return value


def _nonblank_name(value):
    if not value.strip():
        raise ValueError("names must not be blank")
    return value


PartIds = Annotated[
    list[PartId],
    Field(strict=True, min_length=1, max_length=100),
    AfterValidator(_unique_values),
]
FeatureName = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128),
    AfterValidator(_nonblank_name),
]
FeatureTypes = Annotated[
    list[FeatureName],
    Field(strict=True, min_length=1, max_length=32),
    AfterValidator(_unique_values),
]
Fields = Annotated[
    list[FeatureName],
    Field(strict=True, max_length=32),
    AfterValidator(_unique_values),
]
RecognizeFeatureTypes = Annotated[
    list[RecognizeFeatureType],
    Field(strict=True, min_length=1, max_length=len(RECOGNITION_OPTIONS)),
    AfterValidator(_unique_values),
]
RecognitionNumber = int | float
ExpectedPlanSha256 = Annotated[
    str,
    Field(strict=True, pattern=r"^[0-9a-f]{64}$"),
]
SnapshotSha256 = ExpectedPlanSha256
RecognizeBackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
    AfterValidator(_nonblank_name),
]


class RecognitionParameters(BaseModel):
    """Explicit native-recognition thresholds; no threshold has an operational default."""

    model_config = ConfigDict(extra="forbid", strict=True)

    fillet_max_radius: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    fillet_min_angle: Annotated[
        RecognitionNumber, Field(ge=0, lt=180, allow_inf_nan=False)
    ] | None = None
    chamfer_max_width: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    chamfer_min_angle: Annotated[
        RecognitionNumber, Field(ge=0, lt=180, allow_inf_nan=False)
    ] | None = None
    chamfer_max_angle: Annotated[
        RecognitionNumber, Field(gt=0, lt=180, allow_inf_nan=False)
    ] | None = None
    hole_max_diameter: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    special_fe_break_angle: Annotated[
        RecognitionNumber, Field(ge=0, lt=180, allow_inf_nan=False)
    ] | None = None
    special_geom_break_angle: Annotated[
        RecognitionNumber, Field(ge=0, lt=180, allow_inf_nan=False)
    ] | None = None
    special_sharp: Annotated[bool, Field(strict=True)] | None = None
    stamp_max_height: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    stamp_max_size: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    flange_2d_min_width: Annotated[
        RecognitionNumber, Field(ge=0, allow_inf_nan=False)
    ] | None = None
    flange_2d_max_width: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    logo_max_height: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    logo_max_size: Annotated[
        RecognitionNumber, Field(gt=0, allow_inf_nan=False)
    ] | None = None
    logo_allow_base_fillets: Annotated[bool, Field(strict=True)] | None = None
    logo_base_fillet_min_angle: Annotated[
        RecognitionNumber, Field(ge=0, lt=180, allow_inf_nan=False)
    ] | None = None
    fastener_embedded_bolts: Annotated[bool, Field(strict=True)] | None = None
    fastener_embedded_clips: Annotated[bool, Field(strict=True)] | None = None


def register(server, submit):
    def reject_list(message, operation_id, expected_target, expected_model):
        return ToolResult(
            ok=False,
            status="failed",
            operation_id=operation_id,
            target=expected_target,
            model=expected_model.model_dump(mode="json"),
            error=ToolError(code="MODEL_FEATURES_LIST_REJECTED", message=message),
        ).as_mcp()

    def reject_recognize(message, operation_id, expected_target, expected_model):
        return ToolResult(
            ok=False,
            status="failed",
            operation_id=operation_id,
            target=expected_target,
            model=expected_model.model_dump(mode="json"),
            error=ToolError(code="MODEL_FEATURES_RECOGNIZE_REJECTED", message=message),
        ).as_mcp()

    @server.tool(name="ansa_model_features_status", structured_output=True)
    def ansa_model_features_status(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        part_ids: PartIds,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """只读查询当前 deck 显式 Part 的原始 Features Status、Feature 数量与类型计数。

        part_ids 为 1–100 个唯一 ANSAPART ID，不支持 all/visible；不识别、不更新模型。
        区分未识别、Recognized 但零 Feature、原生读取失败；失败数量为 null，不当作零。
        归属来自 get_features_of_part，不依赖 GetEntityPart。大结果通过 mesh_evidence_page 读取。
        """
        return submit(
            "model_features_status",
            {"deck": deck, "part_ids": part_ids},
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    @server.tool(name="ansa_model_features_list", structured_output=True)
    def ansa_model_features_list(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        part_ids: PartIds,
        feature_types: FeatureTypes | None = None,
        fields: Fields | None = None,
        offset: Offset = 0,
        limit: Limit = 100,
        ttl_seconds: TTL = 300,
        include_contents: Annotated[bool, Field(strict=True)] = False,
        expected_snapshot_sha256: SnapshotSha256 | None = None,
    ) -> Annotated[CallToolResult, ToolResult]:
        """只读列出当前 deck 显式 Part 已有 Feature，保留类型、ID 和 Part 归属。

        fields=None 读取存在的常用卡片字段；fields=[] 仅标识与可用字段名。
        feature_types 按原生类型名原值筛选；缺失字段、读取错误和不完整集合分别披露。
        按 Part ID、类型、Feature ID 实时偏移分页，模型变化后从 offset=0 重查。
        include_contents=True 时首批返回 FILLET、CHAMFER、HOLE 2D 的原生 contents、
        实际 FACE/CONS 关联、证据状态、持久 report_id 和 snapshot_sha256；snapshot 不含
        offset/limit/fields，分页可使用同一 hash 复核。expected_snapshot_sha256 仅在
        include_contents=True 时可用于比较旧 hash，失配返回 stale/complete=false。
        查询会原生复核证据时效，但不隐式识别、清理或更新；不保证既有 Feature 的识别
        参数或分类已随当前模型更新。零记录不证明几何没有特征。大结果使用
        mesh_evidence_page。
        contents 若含 SHELL，首批只接受同 Part 且直接 FACE 宏完整覆盖的原生附属成员；
        cad_contents 与 attached_fe 分开返回，附属 FE 仅证明成员归属。
        """
        if expected_snapshot_sha256 is not None and not include_contents:
            return reject_list(
                "expected_snapshot_sha256 requires include_contents=true",
                operation_id,
                expected_target,
                expected_model,
            )

        params = {
            "deck": deck,
            "part_ids": part_ids,
            "feature_types": feature_types,
            "fields": fields,
            "offset": offset,
            "limit": limit,
        }
        if include_contents:
            params["include_contents"] = True
            if expected_snapshot_sha256 is not None:
                params["expected_snapshot_sha256"] = expected_snapshot_sha256

        return submit(
            "model_features_list",
            params,
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    @server.tool(name="ansa_model_features_recognize", structured_output=True)
    def ansa_model_features_recognize(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        part_ids: PartIds,
        feature_types: RecognizeFeatureTypes,
        parameters: RecognitionParameters,
        action: Literal["plan", "apply"] = "plan",
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: RecognizeBackupPath | None = None,
        ttl_seconds: TTL = 300,
        modelling: ModellingMode | None = None,
        input_kind: RecognitionInputKind = "cad",
    ) -> Annotated[CallToolResult, ToolResult]:
        """受控规划或应用显式 Part 的 ANSA 原生特征识别。

        调用按当前 NASTRAN、ABAQUS、LS-DYNA、ANSYS 或 OPTISTRUCT 模型及写入许可校验。

        action=plan 默认执行只读识别计划，用于核对所选类型、阈值和计划 SHA；不得携带
        expected_plan_sha256 或 backup_path。action=apply 必须同时携带计划 SHA 和新备份路径，
        实际写入前核验备份。计划和应用都会拒绝遗漏目标 Part 已有 Feature 类别的请求。

        共享契约覆盖 FILLET、CHAMFER、HOLE 2D、SPECIAL PERIMETER、STAMP、FLANGE 2D、
        RIB 2D、LOGO、HOLE 3D、FLANGE 3D、FASTENER 共 11 类。未提供 modelling 时仅接受
        前三个兼容类别；其他类别必须显式指定 Shell 或 Solid，类别须符合所选模式。
        所选类别要求共享映射中的完整参数组并禁止多余参数，无参数类别可使用 parameters={}。

        默认识别 CAD Part。Shell 模式仅选 RIB 2D 时，可显式指定 input_kind=shell_mesh
        识别只含壳单元且无 CAD FACE 的 Part。保持已有 FE 周界锁定，ANSA 可新建所选范围内的
        FE 周界。FASTENER 依赖 Design Manager（DM）连接，公开端到端验收暂缓。应用会恢复临时识别配置；超时或断线后先查询原
        operation_id，不更换键重放。缺失或无效的跨字段组合会直接拒绝，不提交识别任务。
        """
        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject_recognize(
                    "plan does not accept expected_plan_sha256 or backup_path",
                    operation_id,
                    expected_target,
                    expected_model,
                )
        elif expected_plan_sha256 is None or backup_path is None:
            return reject_recognize(
                "apply requires expected_plan_sha256 and backup_path",
                operation_id,
                expected_target,
                expected_model,
            )

        try:
            parameter_values = validate_recognition_request(
                feature_types,
                parameters.model_dump(exclude_none=True),
                modelling,
                input_kind=input_kind,
            )
        except ValueError as exc:
            return reject_recognize(
                str(exc),
                operation_id,
                expected_target,
                expected_model,
            )

        params = {
            "deck": deck,
            "part_ids": part_ids,
            "feature_types": feature_types,
            "parameters": parameter_values,
        }
        if modelling is not None:
            params["modelling"] = modelling
        if input_kind != "cad":
            params["input_kind"] = input_kind
        if action == "plan":
            return submit(
                "model_features_recognize_plan",
                params,
                operation_id,
                expected_target,
                expected_model,
                ttl_seconds,
            )
        return submit(
            "model_features_recognize",
            {
                **params,
                "expected_plan_sha256": expected_plan_sha256,
                "backup_path": backup_path,
            },
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    for name in (
        "ansa_model_features_status",
        "ansa_model_features_list",
        "ansa_model_features_recognize",
    ):
        _forbid_extra_arguments(server, name)


__all__ = ["register"]
