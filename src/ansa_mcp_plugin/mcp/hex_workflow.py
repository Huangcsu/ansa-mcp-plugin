"""Public controls for the opt-in complex hex workflow."""

from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments
from .mesh_workflow import MergeNodesRequest


Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
PathText = Annotated[str, Field(min_length=1, max_length=1024)]
EntityId = Annotated[int, Field(strict=True, gt=0)]
OperationId = Annotated[str, Field(min_length=1, max_length=128)]


class HexReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Literal["switch", "restore", "partition", "mesh", "finish"]
    summary: Annotated[str, Field(min_length=1, max_length=200)]
    plan_revision: Annotated[int, Field(strict=True, gt=0)] | None = None
    plan_path: PathText | None = None
    plan_sha256: Digest | None = None
    review_image: PathText | None = None
    review_image_sha256: Digest | None = None
    step_path: PathText | None = None
    checkpoint_path: PathText | None = None
    checkpoint_sha256: Digest | None = None
    source_step_path: PathText | None = None
    export_receipt: PathText | None = None
    cad_plan_sha256: Digest | None = None
    backup_path: PathText | None = None
    face_ids: Annotated[list[EntityId], Field(max_length=120)] = Field(default_factory=list)
    volume_ids: Annotated[list[EntityId], Field(max_length=20)] = Field(default_factory=list)
    shell_ids: Annotated[list[EntityId], Field(max_length=200)] = Field(default_factory=list)
    freeze_source: Annotated[bool, Field(strict=True)] = False
    merge_request: MergeNodesRequest | None = None
    readback_operations: Annotated[list[OperationId], Field(max_length=32)] = Field(default_factory=list)
    target_length: Annotated[FiniteFloat, Field(gt=0)] | None = None
    allow_cpenta: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def validate_phase(self):
        if self.phase != "finish" and not all((self.plan_revision, self.plan_path, self.plan_sha256)):
            raise ValueError("Provide the plan revision, absolute YAML path and file SHA-256")
        if bool(self.review_image) != bool(self.review_image_sha256):
            raise ValueError("Provide both the review image and its SHA-256")
        if self.phase == "switch" and not all(
                (self.step_path, self.export_receipt, self.cad_plan_sha256, self.backup_path)):
            raise ValueError("Switch requires the STEP, export receipt, CAD plan SHA-256 and backup path")
        if self.phase == "restore" and not all(
                (self.checkpoint_path, self.checkpoint_sha256, self.backup_path)):
            raise ValueError("Restore requires an existing .ansa checkpoint, its SHA-256 and a new backup path")
        if self.phase in {"partition", "mesh"} and not self.readback_operations:
            raise ValueError("Provide native plan/readback operation IDs")
        if self.shell_ids and (self.phase != "mesh" or self.volume_ids):
            raise ValueError("Sweep review requires mesh phase without VOLUME IDs")
        if self.freeze_source and not self.shell_ids:
            raise ValueError("freeze_source requires a sweep review")
        if self.merge_request is not None and (
            self.phase != "mesh" or self.face_ids or self.volume_ids or self.shell_ids
            or self.allow_cpenta or self.merge_request.pairs[0].source.type != "GRID"
        ):
            raise ValueError("Review GRID pairs separately in mesh phase")
        if self.phase == "mesh" and self.target_length is None:
            raise ValueError("Mesh review requires the formal target length")
        return self


def register(server, service):
    @server.tool(structured_output=True)
    def ansa_hex_workflow(
        action: Literal["begin", "propose", "status"],
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        review: HexReview | None = None,
    ) -> Annotated[CallToolResult, ToolResult]:
        """保护复杂六面体任务的检查点恢复、换模、分块及首验写入。

        begin 后在当前模型范围内执行只读取证。propose 提交指定修订与范围，由用户在绑定
        ANSA 面板确认。status 在 pending 时用 review_delivered 表示当前桥接端是否已接收提议。
        只有 approved 表示该提议获批。restore 只批准一次带备份的原生 .ansa 打开；stale 时
        重新核对目标和模型并重新提议。finish 也需面板确认。
        直扫每组提交源 face_ids、shell_ids、freeze_source 和预检、groups 分页、FACE 范围回执。
        预检组明确 require_fe_only=true 时仅提交 shell_ids、预检及 groups 分页，不冻结。
        合并 GRID 单独提交 mesh 阶段的 merge_request 和全部节点的 ansa_node_coordinates 回执。
        """
        try:
            if (action == "propose") != (review is not None):
                raise ValueError("Only propose accepts a review")
            result = service.hex_workflow(
                action, expected_target.model_dump(), expected_model.model_dump(),
                None if review is None else review.model_dump(mode="json"),
            )
            return ToolResult(ok=True, status=result["state"], data=result,
                              target=expected_target, model=expected_model.model_dump()).as_mcp()
        except (OSError, RuntimeError, ValueError, LookupError, TypeError) as exc:
            return ToolResult(ok=False, status="failed", target=expected_target, error=ToolError(
                code="HEX_WORKFLOW_REJECTED", message=str(exc))).as_mcp()

    _forbid_extra_arguments(server, "ansa_hex_workflow")
