"""当前 MCP stdio → 后端 → TCP → 模拟主线程桥接的最小闭环检查。"""

import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from stage_two_simulated import FakeBridge
from stage_three_ansa import EXPECTED_TOOLS
from ansa_mcp_plugin.backend.service import Service

ROOT = Path(__file__).resolve().parents[2]


async def check_short_read(session, bridge, target, model):
    calls = []

    def native_summary(state, tool, params):
        state.assert_main()
        assert tool == "model_summary", tool
        calls.append(params)
        return {"total_count": 3}

    async def call(tool, arguments):
        result = await session.call_tool(tool, arguments)
        assert not result.isError, result
        return result.structuredContent

    context = {"expected_target": target, "expected_model": model}
    with patch("ansa_mcp_bridge.operations.execute", side_effect=native_summary):
        completed = await call("ansa_model_summary", {**context, "operation_id": "inline-summary"})
        assert completed["status"] == "succeeded" and completed["data"]["acked"], completed
        assert completed["data"]["result"]["total_count"] == 3, completed
        assert completed["task_id"] and completed["operation_id"] == "inline-summary", completed

        bridge.state.pause_claim.set()
        try:
            pending = await call("ansa_model_summary", {**context, "operation_id": "pending-summary"})
            assert pending["status"] == "queued" and pending["task_id"], pending
            assert len(calls) == 1, calls
        finally:
            bridge.state.pause_claim.clear()

        resumed = await call("ansa_task_query", {"task_id": pending["task_id"], "wait_ms": 5000})
        assert resumed["status"] == "succeeded" and resumed["task_id"] == pending["task_id"], resumed
        replay = await call("ansa_model_summary", {**context, "operation_id": "pending-summary"})
        assert replay["status"] == "succeeded" and replay["task_id"] == pending["task_id"], replay
        assert len(calls) == 2, calls


async def check(runtime_home):
    seed = Service(runtime_home)
    token = seed.token
    seed.close()
    bridge = FakeBridge(runtime_home, token)
    try:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-m", "ansa_mcp_plugin", "--direct-backend", "--runtime-home", str(runtime_home)],
            env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=15)) as session:
                await session.initialize()
                listed = await session.list_tools()
                assert {tool.name for tool in listed.tools} == EXPECTED_TOOLS
                assert all(tool.outputSchema and "ok" in tool.outputSchema["properties"] for tool in listed.tools)
                # 只做 MCP 初始化和工具发现，尚未查询连接或模型；桥接应自行完成首次探测。
                for _ in range(100):
                    if getattr(bridge.state, "startup_probe", {}).get("state") == "ready":
                        break
                    await asyncio.sleep(0.05)
                assert bridge.state.startup_probe["state"] == "ready", bridge.state.startup_probe
                assert not (bridge.state.authorization or {}).get("active")
                status = await session.call_tool("ansa_connection_status", {})
                assert not status.isError
                content = status.structuredContent
                assert content is not None, status.content
                assert content["data"]["active_target"] is None
                assert any(item["instance_id"] == bridge.state.instance_id for item in content["data"]["instances"])
                unbound = await session.call_tool("ansa_model_snapshot", {"expected_target": {
                    "backend_id": content["data"]["backend_id"], "instance_id": bridge.state.instance_id,
                    "session_id": bridge.state.session_id, "generation": 1}})
                assert unbound.isError
                assert unbound.structuredContent["error"]["code"] == "SNAPSHOT_REJECTED"
                try:
                    Service(runtime_home)
                    raise AssertionError("Second backend unexpectedly started")
                except RuntimeError:
                    pass
                bridge.transport.request_bind()
                active = None
                for _ in range(60):
                    status = await session.call_tool("ansa_connection_status", {})
                    active = status.structuredContent["data"]["active_target"]
                    if active:
                        break
                    await asyncio.sleep(0.1)
                assert active is not None, status.structuredContent
                snapshot = await session.call_tool("ansa_model_snapshot", {"expected_target": active})
                assert not snapshot.isError, snapshot.content
                assert snapshot.structuredContent["data"]["instance_id"] == bridge.state.instance_id
                assert snapshot.structuredContent["data"]["main_thread"]
                await check_short_read(session, bridge, active, {"epoch": snapshot.structuredContent["data"]["model"]["epoch"]})
                print(json.dumps({"ok": True, "tools": [tool.name for tool in listed.tools],
                                  "instance_id": bridge.state.instance_id,
                                  "startup_probe_before_model_query": True,
                                  "second_backend_rejected": True, "unbound_execution_rejected": True,
                                  "short_read_inline_and_recoverable": True}))
    finally:
        bridge.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-home", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(check(args.runtime_home))


if __name__ == "__main__":
    main()
