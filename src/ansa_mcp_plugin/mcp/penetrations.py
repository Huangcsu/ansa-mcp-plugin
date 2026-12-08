"""MCP tool registration for explicitly scoped mesh penetrations."""

from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import Field

from .schemas import ExpectedModel, ExpectedTarget, ToolResult


OperationId = Annotated[str, Field(min_length=1, max_length=128)]
Deck = Annotated[int, Field(strict=True, ge=1)]
ShellId = Annotated[int, Field(strict=True, ge=1)]
ShellIds = Annotated[list[ShellId], Field(min_length=1, max_length=200)]
Factor = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
TTL = Annotated[int, Field(strict=True, ge=0, le=86400)]


def register(server, submit):
    @server.tool(name="ansa_mesh_penetrations", structured_output=True)
    def ansa_mesh_penetrations(
        operation_id: OperationId,
        expected_target: ExpectedTarget,
        expected_model: ExpectedModel,
        deck: Deck,
        first_ids: ShellIds,
        second_ids: ShellIds,
        thickness_mode: Literal["property", "user"],
        factor: Factor,
        ttl_seconds: TTL = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """只读检查两组显式一阶四边形或三角形，单组 1–200 项。

        property 模式使用 NASTRAN PSHELL 的正厚度，factor 为倍率。
        user 模式支持 NASTRAN、ABAQUS 和 LS-DYNA，factor 为模型单位下的正有限厚度。
        两组需引用不同的有效壳属性。ABAQUS 和 LS-DYNA 的 user 模式厚度证据来自 factor。
        仅检查组间，隐藏单元仍参与；分别返回相交、穿透和并集实体，原生计数不代表壳对数。
        不修复或改变显示、卡片和模型文件。
        """
        return submit(
            "mesh_penetrations",
            {
                "deck": deck,
                "first_ids": first_ids,
                "second_ids": second_ids,
                "thickness_mode": thickness_mode,
                "factor": factor,
            },
            operation_id,
            expected_target,
            expected_model,
            ttl_seconds,
        )

    tool_manager = getattr(server, "_tool_manager", None)
    get_tool = getattr(tool_manager, "get_tool", None)
    tool = get_tool("ansa_mesh_penetrations") if callable(get_tool) else None
    if tool is None:
        raise RuntimeError("FastMCP strict argument validation is unavailable")
    argument_model = getattr(getattr(tool, "fn_metadata", None), "arg_model", None)
    if argument_model is None or not hasattr(argument_model, "model_config"):
        raise RuntimeError("FastMCP strict argument validation is unavailable")
    # FastMCP 默认忽略未知字段；拒绝额外的 fix 等写入参数。
    argument_model.model_config["extra"] = "forbid"
    argument_model.model_rebuild(force=True)
    tool.parameters = argument_model.model_json_schema(by_alias=True)


__all__ = ["register"]
