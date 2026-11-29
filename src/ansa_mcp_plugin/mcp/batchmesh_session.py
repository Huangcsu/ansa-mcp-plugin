"""MCP contracts for Batch Mesh Session creation and parameter editing."""

from pathlib import Path
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


OperationId = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
PartId = Annotated[int, Field(strict=True, ge=1)]
SessionId = Annotated[int, Field(strict=True, ge=1)]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]
ExpectedPlanSha256 = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
ZoneWidth = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
ZoneWidths = Annotated[list[ZoneWidth], Field(strict=True, min_length=1, max_length=128)]
RoundHoleNodes = Annotated[int, Field(strict=True, ge=3)] | Literal["auto"]


class RoundHoleDiameterRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_diameter: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
    max_diameter: ZoneWidth
    nodes: RoundHoleNodes
    zone_widths: ZoneWidths | None = None


RoundHoleDiameterRules = Annotated[list[RoundHoleDiameterRule], Field(strict=True, min_length=1, max_length=128)]
Hole3DDiameterRules = Annotated[list[RoundHoleDiameterRule], Field(strict=True, min_length=1, max_length=127)]
FixedRows = Annotated[int, Field(strict=True, ge=1)]


class Flange2DRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_width: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
    max_width: ZoneWidth
    rows: FixedRows | None = None
    target_length: ZoneWidth | None = None

    @model_validator(mode="after")
    def validate_width_and_control(self):
        if self.min_width >= self.max_width:
            raise ValueError("flange width bounds must be increasing")
        if (self.rows is None) == (self.target_length is None):
            raise ValueError("each flange rule requires exactly one of rows or target_length")
        return self


Flange2DRules = Annotated[list[Flange2DRule], Field(strict=True, min_length=1, max_length=128)]


class SharpPerimeterZones(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_height: ZoneWidth
    growth_factor: Annotated[float, Field(strict=True, ge=1, allow_inf_nan=False)]
    layers: FixedRows


class SharpPerimeterTreatment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_length: ZoneWidth | None = None
    freeze_spacing: Literal[True] | None = None
    zones: SharpPerimeterZones | None = None

    @model_validator(mode="after")
    def validate_spacing_or_zones(self):
        if self.max_length is None and self.freeze_spacing is None and self.zones is None:
            raise ValueError("sharp_perimeter requires max_length, freeze_spacing or zones")
        if self.max_length is not None and self.freeze_spacing is not None:
            raise ValueError("freeze_spacing cannot be combined with max_length")
        return self

BatchParameterName = Literal[
    "bm_features_handling",
    "existing_mesh_treatment",
    "element_type",
    "target_element_length",
    "macro_perimeters",
    "orientation_definition",
    "recognize_holes_2d",
    "treat_holes_2d",
    "recognize_holes_3d",
    "treat_holes_3d",
    "treat_fillets",
    "treat_chamfers",
    "treat_flanges_2d",
    "treat_stamps",
    "stamps_apply_dm_representation",
    "treat_special_perimeters",
    "rule_hole_2d",
    "treatment_hole_2d",
    "rule_hole_3d",
    "treatment_hole_3d",
    "rule_fillet",
    "treatment_fillet",
    "rule_chamfer",
    "treatment_chamfer",
    "rule_flange_2d",
    "treatment_flange_2d",
    "rule_stamp",
    "treatment_stamp",
    "rule_special_perimeter",
    "treatment_special_perimeter",
]
PARAMETER_FAMILIES = ("hole_2d", "hole_3d", "fillet", "chamfer", "flange_2d", "stamp", "special_perimeter")
REPEATED_PARAMETERS = frozenset(f"{kind}_{family}" for family in PARAMETER_FAMILIES for kind in ("rule", "treatment"))


def _single_line(value):
    if not value.strip() or "\n" in value or "\r" in value:
        raise ValueError("Batch Mesh parameter strings must be non-empty single-line values")
    return value


def _absolute_ansa_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.casefold() != ".ansa":
        raise ValueError("backup_path must be an absolute .ansa file path")
    return value


ParameterText = Annotated[str, Field(strict=True), AfterValidator(_single_line)]
ParameterList = Annotated[
    list[ParameterText],
    Field(strict=True, min_length=1, max_length=128),
]
ParameterValue = ParameterText | ParameterList


def _unique(value):
    if len(set(value)) != len(value):
        raise ValueError("fields must not contain duplicates")
    return value


def _unique_part_ids(value):
    if len(set(value)) != len(value):
        raise ValueError("part_ids must not contain duplicates")
    return value


def _valid_session_name(value):
    if (
        not value
        or value != value.strip()
        or any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in value)
    ):
        raise ValueError(
            "name must be non-empty, have no leading or trailing whitespace, "
            "and contain no control characters"
        )
    return value


def _validate_parameter_types(value):
    invalid = sorted(
        name for name, item in value.items()
        if (name in REPEATED_PARAMETERS) != (type(item) is list)
    )
    if invalid:
        raise ValueError(
            "rule_* and treatment_* parameters must be list[str]; "
            "other parameters must be str: " + ", ".join(invalid)
        )
    empty = sorted(
        name for name in REPEATED_PARAMETERS
        if name in value and not value[name]
    )
    if empty:
        raise ValueError(
            "rule_* and treatment_* parameters must be non-empty lists: "
            + ", ".join(empty)
        )
    unpaired = sorted(
        family
        for family in PARAMETER_FAMILIES
        if ((f"rule_{family}" in value) != (f"treatment_{family}" in value))
    )
    if unpaired:
        raise ValueError(
            "rule_* and treatment_* parameters must be submitted as complete pairs: "
            + ", ".join(unpaired)
        )
    return value


ReadFields = Annotated[
    list[BatchParameterName],
    Field(strict=True, min_length=1, max_length=16),
    AfterValidator(_unique),
]
Parameters = Annotated[
    dict[BatchParameterName, ParameterValue],
    Field(strict=True, min_length=1, max_length=16),
    AfterValidator(_validate_parameter_types),
]
BackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
    AfterValidator(_single_line),
]
NewBackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
    AfterValidator(_single_line),
    AfterValidator(_absolute_ansa_path),
]
SessionName = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128),
    AfterValidator(_valid_session_name),
]
PartIds = Annotated[
    list[PartId],
    Field(strict=True, min_length=1, max_length=1000),
    AfterValidator(_unique_part_ids),
]


def register(server, submit):
    def reject(message, operation_id, expected_target, expected_model):
        return ToolResult(
            ok=False,
            status="failed",
            operation_id=operation_id,
            target=expected_target,
            model=expected_model.model_dump(mode="json"),
            error=ToolError(code="BATCHMESH_SESSION_REJECTED", message=message),
        ).as_mcp()

    @server.tool(name="ansa_batchmesh_session", structured_output=True)
    def ansa_batchmesh_session(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        session_id: SessionId,
        action: Literal["read", "plan", "apply"],
        fields: ReadFields | None = None,
        parameters: Parameters | None = None,
        round_hole_nodes: RoundHoleNodes | None = None,
        round_hole_zone_widths: ZoneWidths | None = None,
        round_hole_diameter_rules: RoundHoleDiameterRules | None = None,
        hole_3d_diameter_rules: Hole3DDiameterRules | None = None,
        fillet_rows: FixedRows | None = None,
        flange_2d_rules: Flange2DRules | None = None,
        chamfer_off: Literal[True] | None = None,
        chamfer_sharpen: Literal[True] | None = None,
        chamfer_split: Literal[True] | None = None,
        stamp_rows: FixedRows | None = None,
        sharp_perimeter: SharpPerimeterTreatment | None = None,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """读取或修改一个既有 Batch Mesh Session 的原生参数。

        deck 必须与当前 ANSA 模型一致，本入口以该 deck 的通用 Session/Part
        路径执行参数读取和回读。
        read 必须显式提供 fields；返回值保留 GetSessionParameters 的原生 str/list 类型。
        plan 接受 parameters 或结构化圆孔、圆角设置，绑定当前目标/模型、
        Session 卡片、成员 Part 和完整原参数。round_hole_nodes 支持固定的原生圆弧段节点数或 auto。
        round_hole_zone_widths 按从孔边向外的顺序设置每道 Washer Zone 宽度，采用模型长度单位。
        round_hole_diameter_rules 按输入顺序配置 Round 孔径区间，每档指定 nodes 与可选 zone_widths。
        hole_3d_diameter_rules 使用相同孔径分档形状配置已识别的 Holes 3D。
        异径直通孔的两端须按规则顺序命中同一档，台阶孔按 ANSA 已识别的各段处理。
        原生 recognize_holes_3d 仅可省略或设为 false，treat_holes_3d 仅可省略或设为 true。
        flange_2d_rules 按翻边宽度筛选，各档指定固定跨宽 rows 或局部 target_length。
        chamfer_off=True、chamfer_sharpen=True 和 chamfer_split=True 分别设置倒角
        Default 的 off、sharpen 或 split，三者互斥。配置 sharpen 或 split 后，执行还需
        分别提供对应的 run 授权；split 会改变目标 CAD/Feature 拓扑。
        stamp_rows 为冲压 Default 设置固定行数。
        sharp_perimeter 配置锐边目标间距、保留已有间距或各向异性四边形边带。
        它替换此前该参数管理的分档，保留其他规则及 Default。与不分档的两个 Round 参数分次提交。
        fillet_rows 配置 Session 的 Default 圆角固定跨宽行数，已有筛选规则继续优先。
        结构化圆孔设置自动启用 Holes 2D treatment，可与其他普通参数合用。
        同一次请求不能混用结构化圆孔设置与原生 Hole 2D 规则/Treatment 成对参数。
        apply 还必须提供 plan 返回的 expected_plan_sha256 和新 backup_path。
        rule_* 与 treatment_* 必须按同一后缀成对提交；两者都必须是非空 list[str]，
        单条规则也放在列表中。原生可能按整组刷新，不能单独编辑一边。
        工具只更新参数，不创建/运行 Session，不写单 Feature 绑定，也不立即生成网格。
        参数值仅为以后运行 Session 的输入，不证明规则符合工程目的。
        """
        unrestricted_round = round_hole_nodes is not None or round_hole_zone_widths is not None
        round_hole_rule = unrestricted_round or round_hole_diameter_rules is not None
        structured_rules = round_hole_rule or hole_3d_diameter_rules is not None or any(
            option is not None
            for option in (
                fillet_rows,
                flange_2d_rules,
                chamfer_off,
                chamfer_sharpen,
                chamfer_split,
                stamp_rows,
                sharp_perimeter,
            )
        )
        if action == "read":
            if fields is None or parameters is not None or structured_rules:
                return reject(
                    "read requires fields and does not accept parameter updates",
                    operation_id, expected_target, expected_model,
                )
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject(
                    "read does not accept expected_plan_sha256 or backup_path",
                    operation_id, expected_target, expected_model,
                )
            return submit(
                "batchmesh_session_read",
                {"deck": deck, "session_id": session_id, "fields": fields},
                operation_id,
                expected_target,
                expected_model,
                ttl_seconds,
            )

        if (parameters is None and not structured_rules) or fields is not None:
            return reject(
                f"{action} requires parameters or a structured Treatment setting and does not accept fields",
                operation_id, expected_target, expected_model,
            )
        common = {"deck": deck, "session_id": session_id}
        if parameters is not None:
            common["parameters"] = parameters
        if round_hole_rule:
            if parameters is not None and (
                {"rule_hole_2d", "treatment_hole_2d"} & parameters.keys()
                or parameters.get("treat_holes_2d", "true").casefold() != "true"
            ):
                return reject(
                    "structured round-hole options conflict with explicit Holes 2D rules or disabled treatment",
                    operation_id, expected_target, expected_model,
                )
            if round_hole_nodes is not None:
                common["round_hole_nodes"] = round_hole_nodes
            if round_hole_zone_widths is not None:
                common["round_hole_zone_widths"] = round_hole_zone_widths
            if round_hole_diameter_rules is not None:
                if unrestricted_round or any(rule.min_diameter >= rule.max_diameter for rule in round_hole_diameter_rules):
                    return reject(
                        "diameter rules require increasing bounds and a separate request from unrestricted Round settings",
                        operation_id, expected_target, expected_model,
                    )
                common["round_hole_diameter_rules"] = [rule.model_dump(exclude_none=True) for rule in round_hole_diameter_rules]
        if hole_3d_diameter_rules is not None:
            if parameters is not None and (
                {"rule_hole_3d", "treatment_hole_3d"} & parameters.keys()
                or parameters.get("treat_holes_3d", "true").casefold() != "true"
                or parameters.get("recognize_holes_3d", "false").casefold() != "false"
            ):
                return reject(
                    "structured Holes 3D options require existing recognized holes and enabled treatment "
                    "without explicit Holes 3D rules",
                    operation_id,
                    expected_target,
                    expected_model,
                )
            if any(rule.min_diameter >= rule.max_diameter for rule in hole_3d_diameter_rules):
                return reject(
                    "Holes 3D diameter rules require increasing bounds",
                    operation_id,
                    expected_target,
                    expected_model,
                )
            common["hole_3d_diameter_rules"] = [
                rule.model_dump(exclude_none=True) for rule in hole_3d_diameter_rules
            ]
        if fillet_rows is not None:
            if parameters is not None and (
                {"rule_fillet", "treatment_fillet"} & parameters.keys()
                or parameters.get("treat_fillets", "true").casefold() != "true"
            ):
                return reject(
                    "fillet_rows conflicts with explicit Fillet rules or disabled treatment",
                    operation_id, expected_target, expected_model,
                )
            common["fillet_rows"] = fillet_rows
        if sum(option is not None for option in (chamfer_off, chamfer_sharpen, chamfer_split)) > 1:
            return reject(
                "chamfer_off, chamfer_sharpen and chamfer_split are mutually exclusive",
                operation_id,
                expected_target,
                expected_model,
            )
        for option, value, family, flag in (
            ("flange_2d_rules", flange_2d_rules, "flange_2d", "treat_flanges_2d"),
            ("chamfer_off", chamfer_off, "chamfer", "treat_chamfers"),
            ("chamfer_sharpen", chamfer_sharpen, "chamfer", "treat_chamfers"),
            ("chamfer_split", chamfer_split, "chamfer", "treat_chamfers"),
            ("stamp_rows", stamp_rows, "stamp", "treat_stamps"),
            ("sharp_perimeter", sharp_perimeter, "special_perimeter", "treat_special_perimeters"),
        ):
            if value is not None and parameters is not None and (
                {f"rule_{family}", f"treatment_{family}"} & parameters.keys()
                or parameters.get(flag, "true").casefold() != "true"
            ):
                return reject(
                    f"{option} conflicts with explicit {family} rules or disabled treatment",
                    operation_id, expected_target, expected_model,
                )
        if flange_2d_rules is not None:
            common["flange_2d_rules"] = [rule.model_dump(exclude_none=True) for rule in flange_2d_rules]
        if chamfer_off is not None:
            common["chamfer_off"] = chamfer_off
        if chamfer_sharpen is not None:
            common["chamfer_sharpen"] = chamfer_sharpen
        if chamfer_split is not None:
            common["chamfer_split"] = chamfer_split
        if stamp_rows is not None:
            if parameters is not None and parameters.get("stamps_apply_dm_representation", "off").casefold() != "off":
                return reject("stamp_rows conflicts with applying a DM representation", operation_id, expected_target, expected_model)
            common["stamp_rows"] = stamp_rows
        if sharp_perimeter is not None:
            common["sharp_perimeter"] = sharp_perimeter.model_dump(exclude_none=True)
        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject(
                    "plan does not accept expected_plan_sha256 or backup_path",
                    operation_id, expected_target, expected_model,
                )
            return submit(
                "batchmesh_session_plan",
                common,
                operation_id,
                expected_target,
                expected_model,
                ttl_seconds,
            )
        if expected_plan_sha256 is None or backup_path is None:
            return reject(
                "apply requires expected_plan_sha256 and backup_path",
                operation_id, expected_target, expected_model,
            )
        return submit(
            "batchmesh_session_apply",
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

    _forbid_extra_arguments(server, "ansa_batchmesh_session")

    @server.tool(name="ansa_batchmesh_session_create", structured_output=True)
    def ansa_batchmesh_session_create(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        action: Literal["plan", "apply"],
        name: SessionName,
        part_ids: PartIds,
        expected_plan_sha256: ExpectedPlanSha256 | None = None,
        backup_path: NewBackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """创建 Batch Mesh Session 并分配显式 Part。

        deck 必须与当前 ANSA 模型一致，本入口以该 deck 的通用 Session/Part
        路径完成创建、分配和回读。
        plan 绑定 deck、会话名称和 1-1000 个唯一 Part ID，不创建 Session。
        apply 还要求计划摘要和新的绝对 .ansa 备份路径，由桥接复核后一次完成
        原生 Session 创建和 Part 分配，回读 ANSA 同时生成的分组和空 Default_Session。
        不运行网格，也不向既有 Session 追加 Part。
        """
        common = {"deck": deck, "name": name, "part_ids": part_ids}
        if action == "plan":
            if expected_plan_sha256 is not None or backup_path is not None:
                return reject(
                    "plan does not accept expected_plan_sha256 or backup_path",
                    operation_id,
                    expected_target,
                    expected_model,
                )
            return submit(
                "batchmesh_session_create_plan",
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
            "batchmesh_session_create_apply",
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

    _forbid_extra_arguments(server, "ansa_batchmesh_session_create")


__all__ = ["register"]
