"""Combine independent catalogue reads without adding a bridge operation."""

import asyncio
import json
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from .schemas import ExpectedModel, ExpectedTarget, ToolError, ToolResult, _forbid_extra_arguments


class Read(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation_id: str = Field(min_length=1, max_length=128)


class Summary(Read):
    tool: Literal["model_summary"]


class Page(Read):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)


class Find(Page):
    tool: Literal["entity_find"]
    pattern: str = Field(min_length=1)
    match: Literal["regex", "exact", "substring", "substring_ignorecase"] = "substring_ignorecase"


class Listing(Page):
    tool: Literal["entity_list"]
    entity_type: str = Field(min_length=1)
    fields: list[str] | None = None


class Get(Read):
    tool: Literal["entity_get"]
    entity_type: str = Field(min_length=1)
    entity_id: int = Field(ge=1)
    fields: list[str] | None = None


def _unique(items):
    if len({item.operation_id for item in items}) != len(items):
        raise ValueError("Each read needs a distinct operation_id")
    return items


Item = Annotated[Summary | Find | Listing | Get, Field(discriminator="tool")]
Reads = Annotated[list[Item], Field(min_length=1, max_length=8), AfterValidator(_unique)]


def register(server, admit_task, read_receipt, wait_ms):
    @server.tool(structured_output=True)
    async def ansa_read_batch(
        expected_target: ExpectedTarget, expected_model: ExpectedModel,
        deck: Annotated[int, Field(strict=True, ge=1)], reads: Reads,
        ttl_seconds: Annotated[int, Field(strict=True, ge=0, le=86400)] = 300,
    ) -> Annotated[CallToolResult, ToolResult]:
        """同一目标、模型和 deck 批量提交最多 8 项独立只读任务，每项使用不同 operation_id。

        tool 仅支持 model_summary、entity_find、entity_list、entity_get。按顺序返回 data.items。
        非原子操作，提交被拒或不确定时停止后续提交。逐项检查状态，未完成或结果省略时用
        ansa_task_query 查询原任务，不重放整批。依赖前项结果的查询分开执行。
        """
        records = []
        for item in reads:
            params = item.model_dump(exclude={"operation_id", "tool"})
            params["deck"] = deck
            record = await asyncio.to_thread(
                admit_task, item.tool, params, item.operation_id, expected_target, expected_model, ttl_seconds,
            )
            records.append(record)
            if isinstance(record, ToolResult) or record["state"] == "unknown":
                break

        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_ms / 1000
        items = []
        remaining_bytes = 256 * 1024
        for item, record in zip(reads, records):
            remaining = max(0, int((deadline - loop.time()) * 1000))
            reply = (await read_receipt(record, remaining)).structuredContent
            receipt = {key: reply[key] for key in (
                "operation_id", "task_id", "status", "ok", "error", "warnings"
            )}
            if "recovery" in reply:
                receipt["recovery"] = reply["recovery"]
            data = reply.get("data")
            if data is not None:
                size = len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
                if size <= remaining_bytes:
                    receipt["data"] = data
                    remaining_bytes -= size
                else:
                    receipt["result_omitted"] = True
            items.append({"tool": item.tool, **receipt})
        for item in reads[len(records):]:
            items.append({"tool": item.tool, "operation_id": item.operation_id,
                          "status": "not_submitted", "ok": False})
        ok = all(item["ok"] for item in items)
        complete = all(item["status"] == "succeeded" for item in items)
        return ToolResult(
            ok=ok, status="succeeded" if complete else "pending" if ok else "partial",
            error=None if ok else ToolError(
                code="BATCH_PARTIAL", message="存在失败、未知或未提交项。逐项检查 data.items，不重放整批。"
            ),
            target=expected_target, model=expected_model.model_dump(), data={"items": items},
        ).as_mcp()

    _forbid_extra_arguments(server, "ansa_read_batch")
