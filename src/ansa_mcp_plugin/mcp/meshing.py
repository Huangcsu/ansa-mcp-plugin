"""Read mesh faces, remesh existing shells and manage mesh settings."""

from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments

OperationId = Annotated[str, Field(min_length=1, max_length=128)]
TTL = Annotated[int, Field(ge=0, le=86400)]
EntityId = Annotated[int, Field(ge=1, strict=True)]
FaceIds = Annotated[list[EntityId], Field(min_length=1, max_length=100)]
ExpectedFields = Annotated[dict[str, Any], Field(min_length=1)]
SettingValue = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
AbsoluteLength = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Deck = Annotated[int, Field(strict=True, ge=1)]


def _absolute_ansa_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.casefold() != ".ansa":
        raise ValueError("backup_path must be an absolute .ansa file path")
    return value


BackupPath = Annotated[
    str,
    Field(strict=True, min_length=1),
    AfterValidator(_absolute_ansa_path),
]


class FaceMeshCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: EntityId
    expected_fields: ExpectedFields
    expected_macro_id: EntityId
    expected_shell_ids: Annotated[list[EntityId], Field(max_length=2000)]


class ShellCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: EntityId
    expected_fields: ExpectedFields


class MeshSettingsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mesh_change_option: SettingValue
    element_type: SettingValue
    element_order: SettingValue
    target_element_length: SettingValue


class MeshSettingsChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_length: AbsoluteLength | None = None
    element_type: Literal["tria", "quad", "mixed"] | None = None
    element_order: Literal["1st Order", "2nd Order"] | None = None

    @model_validator(mode="after")
    def require_change(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("explicit settings values must not be null")
        if not self.model_dump(exclude_none=True):
            raise ValueError("settings must contain at least one supported change")
        return self


FaceConditions = Annotated[list[FaceMeshCondition], Field(min_length=1, max_length=100)]
ShellConditions = Annotated[list[ShellCondition], Field(min_length=1, max_length=200)]


class SurfaceRemeshOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    algorithm: Literal["FREE", "mapped"]
    element_type: Literal["quad", "mixed", "tria"]
    element_order: Literal["1st Order"]
    boundary_policy: Literal["preserve"]
    target_length: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    expected_scope_sha256: Annotated[
        str, Field(pattern=r"^[0-9a-f]{64}$")
    ]
    expected_seed_snapshot_sha256: Annotated[
        str, Field(pattern=r"^[0-9a-f]{64}$")
    ]
    backup_path: Annotated[str, Field(min_length=1)]

    @model_validator(mode="after")
    def require_mapped_quad(self):
        if self.algorithm == "mapped" and self.element_type != "quad":
            raise ValueError("mapped remesh requires element_type='quad'")
        return self


def register(server, original_submit, submit_short_read):
    def submit(tool, params, operation_id, target, model, ttl):
        params = {key: value for key, value in params.items()
                  if not (key == "deck" and value is None)}
        return original_submit(tool, params, operation_id, target, model, ttl)

    def reject_surface(message, operation_id, target, model):
        return ToolResult(
            ok=False,
            status="failed",
            target=target,
            model=model.model_dump(mode="json"),
            operation_id=operation_id,
            error=ToolError(code="MESH_SURFACE_REJECTED", message=message),
        ).as_mcp()

    @server.tool(structured_output=True)
    def ansa_mesh_faces(operation_id: OperationId, expected_target: ExpectedTarget,
                        expected_model: ExpectedModel, face_ids: FaceIds,
                        deck: int | None = None,
                        ttl_seconds: TTL = 300) -> Annotated[CallToolResult, ToolResult]:
        """只读检查 FACE 所属 Macro 和已有 SHELL，取得映射初划或重划所需的 faces 条件。"""
        return submit("mesh_faces", {"face_ids": face_ids, "deck": deck}, operation_id,
                      expected_target, expected_model, ttl_seconds)

    @server.tool(structured_output=True)
    def ansa_mesh_surface_remesh(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        faces: FaceConditions,
        deck: Deck,
        method: Literal["remesh_existing", "remesh_by_length"],
        target_length: AbsoluteLength | None = None,
        element_type: Literal["tria", "quad", "mixed"] | None = None,
        remesh: SurfaceRemeshOptions | None = None,
        backup_path: BackupPath | None = None,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """已有一阶壳网格重划。改尺寸用 remesh_by_length，保留周界用 remesh_existing。

        Read complete conditions using ansa_mesh_faces. For initial whole-Part
        surface meshing, call ansa_batchmesh_shell(action="plan"/"apply"). Use
        ansa_batchmesh_run for an existing Session or ansa_batchmesh_session for its rules.

        remesh_existing preserves native perimeters on 1..4 planar single-FACE
        macros. Supply the complete remesh object, fresh scope and seed hashes,
        and its backup_path. Choose FREE (quad/mixed/tria) or mapped (quad).

        remesh_by_length resizes CAD perimeters and replaces the existing shells,
        including on curved macros. Include all faces sharing the selected CONS
        and supply target_length, element_type and a new absolute .ansa backup_path.

        remesh_existing accepts saved NASTRAN, ABAQUS and LS-DYNA millimeter
        models. remesh_by_length also accepts ANSYS and OPTISTRUCT, plus NX
        Nastran with a verified model lifetime supporting length remesh.
        """
        face_conditions = [face.model_dump(mode="json") for face in faces]
        if any(not face.expected_shell_ids for face in faces):
            return reject_surface(
                "Every selected FACE must have existing shells. Use ansa_batchmesh_shell for "
                "initial whole-Part meshing, or ansa_batchmesh_run for an existing Session.",
                operation_id, expected_target, expected_model,
            )
        if method == "remesh_existing":
            if remesh is None:
                return reject_surface("remesh_existing requires remesh",
                                      operation_id, expected_target, expected_model)
            if target_length is not None or backup_path is not None or element_type not in (None, "tria"):
                return reject_surface("remesh_existing takes sizing, element type and backup in remesh",
                                      operation_id, expected_target, expected_model)
            return submit("mesh_surface_remesh", {
                "deck": deck,
                "faces": face_conditions,
                "remesh": remesh.model_dump(),
            }, operation_id, expected_target, expected_model, ttl_seconds)

        required = {"target_length": target_length, "element_type": element_type, "backup_path": backup_path}
        missing = [name for name, value in required.items() if value is None]
        if missing:
            return reject_surface("remesh_by_length requires " + ", ".join(missing),
                                  operation_id, expected_target, expected_model)
        if remesh is not None:
            return reject_surface("remesh_by_length does not accept remesh",
                                  operation_id, expected_target, expected_model)
        # Keep the existing task key and payload for idempotent re-submission.
        return submit("mesh_surface", {
            **required,
            "deck": deck,
            "method": method,
            "faces": face_conditions,
        }, operation_id, expected_target, expected_model, ttl_seconds)

    _forbid_extra_arguments(server, "ansa_mesh_surface_remesh")

    @server.tool(structured_output=True)
    def ansa_mesh_delete(operation_id: OperationId, expected_target: ExpectedTarget,
                         expected_model: ExpectedModel, entities: ShellConditions,
                         deck: int | None = None,
                         ttl_seconds: TTL = 300) -> Annotated[CallToolResult, ToolResult]:
        """Delete explicitly conditioned shells in NASTRAN, ABAQUS or LS-DYNA. Node and CAD cleanup are disabled."""
        return submit("mesh_delete", {
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "deck": deck,
        }, operation_id, expected_target, expected_model, ttl_seconds)

    @server.tool(structured_output=True)
    async def ansa_mesh_settings(operation_id: OperationId, expected_target: ExpectedTarget,
                                 expected_model: ExpectedModel,
                                 action: Literal["read", "update"] = "read",
                                 expected_settings: MeshSettingsSnapshot | None = None,
                                 settings: MeshSettingsChange | None = None,
                                 ttl_seconds: TTL = 300) -> Annotated[CallToolResult, ToolResult]:
        """Read shell mesh settings or queue an explicit update with complete current-value preconditions. A read may return its completed result after a short wait. This tool does not write defaults files or generate mesh."""
        if action == "read":
            if expected_settings is None and settings is None:
                return await submit_short_read("mesh_settings_read", {}, operation_id,
                                               expected_target, expected_model, ttl_seconds)
            error = "read does not accept expected_settings or settings"
        elif expected_settings is not None and settings is not None:
            return submit("mesh_settings_update", {
                "expected_settings": expected_settings.model_dump(mode="json"),
                "settings": settings.model_dump(mode="json", exclude_none=True),
            }, operation_id, expected_target, expected_model, ttl_seconds)
        else:
            error = "update requires expected_settings and settings"
        return ToolResult(ok=False, status="failed", target=expected_target, model=expected_model.model_dump(mode="json"),
                          operation_id=operation_id,
                          error=ToolError(code="MESH_SETTINGS_REJECTED", message=error)).as_mcp()
