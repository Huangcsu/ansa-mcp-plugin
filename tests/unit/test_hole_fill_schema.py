"""Schema and dispatch contracts for the public hole-fill tool."""

import unittest

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_plugin.mcp.hole_fill import register
from ansa_mcp_plugin.mcp.schemas import ToolResult


class HoleFillSchemaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            self.submitted.append(
                (tool, params, operation_id, expected_target, expected_model, ttl)
            )
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        self.server = FastMCP("hole-fill-schema")
        register(self.server, submit)

    def arguments(self):
        return {
            "operation_id": "hole-fill-plan",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 2,
            },
            "expected_model": {"epoch": 5},
            "deck": 1,
            "part_ids": [4, 2],
            "max_diameter": 12.5,
            "ttl_seconds": 40,
        }

    async def test_strict_schema_and_exact_submission(self):
        schema = self.server._tool_manager.get_tool("ansa_hole_fill").parameters
        properties = schema["properties"]

        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(properties), {
            "operation_id",
            "expected_target",
            "expected_model",
            "deck",
            "part_ids",
            "max_diameter",
            "action",
            "exclude_feature_ids",
            "ttl_seconds",
            "expected_plan_sha256",
            "backup_path",
        })
        self.assertEqual(set(schema["required"]), {
            "operation_id",
            "expected_target",
            "expected_model",
            "deck",
            "part_ids",
            "max_diameter",
        })
        self.assertEqual(properties["action"]["enum"], ["plan", "apply"])
        self.assertEqual(properties["action"]["default"], "plan")
        self.assertEqual(properties["deck"]["minimum"], 1)
        self.assertEqual(properties["part_ids"]["minItems"], 1)
        self.assertEqual(properties["part_ids"]["maxItems"], 100)
        self.assertEqual(properties["part_ids"]["items"]["minimum"], 1)
        self.assertEqual(properties["max_diameter"]["type"], "number")
        self.assertEqual(properties["max_diameter"]["exclusiveMinimum"], 0)
        self.assertEqual(properties["ttl_seconds"]["default"], 300)
        self.assertEqual(properties["ttl_seconds"]["minimum"], 0)
        self.assertEqual(properties["ttl_seconds"]["maximum"], 86400)

        excluded_schema = next(
            item
            for item in properties["exclude_feature_ids"]["anyOf"]
            if item.get("type") == "array"
        )
        self.assertNotIn("minItems", excluded_schema)
        self.assertEqual(excluded_schema["maxItems"], 100)
        self.assertEqual(excluded_schema["items"]["minimum"], 1)

        plan_sha_schema = next(
            item
            for item in properties["expected_plan_sha256"]["anyOf"]
            if item.get("type") == "string"
        )
        self.assertEqual(plan_sha_schema["pattern"], r"^[0-9a-f]{64}$")

        base = self.arguments()
        await self.server.call_tool("ansa_hole_fill", base)
        await self.server.call_tool(
            "ansa_hole_fill",
            {**base, "operation_id": "hole-fill-empty-exclusions", "exclude_feature_ids": []},
        )
        apply_args = {
            **base,
            "operation_id": "hole-fill-apply",
            "action": "apply",
            "exclude_feature_ids": [9, 3],
            "expected_plan_sha256": "a" * 64,
            "backup_path": r"C:\fixtures\hole-fill-backup.ansa",
            "ttl_seconds": 42,
        }
        await self.server.call_tool("ansa_hole_fill", apply_args)

        plan_call, empty_call, apply_call = self.submitted
        self.assertEqual(plan_call[:3], (
            "hole_fill_plan",
            {"deck": 1, "part_ids": [4, 2], "max_diameter": 12.5},
            "hole-fill-plan",
        ))
        self.assertEqual(plan_call[3].model_dump(), base["expected_target"])
        self.assertEqual(plan_call[4].model_dump(), base["expected_model"])
        self.assertEqual(plan_call[-1], 40)
        self.assertEqual(empty_call[0:2], (
            "hole_fill_plan",
            {
                "deck": 1,
                "part_ids": [4, 2],
                "max_diameter": 12.5,
                "exclude_feature_ids": [],
            },
        ))
        self.assertEqual(apply_call[:3], (
            "hole_fill_apply",
            {
                "deck": 1,
                "part_ids": [4, 2],
                "max_diameter": 12.5,
                "exclude_feature_ids": [9, 3],
                "expected_plan_sha256": "a" * 64,
                "backup_path": r"C:\fixtures\hole-fill-backup.ansa",
            },
            "hole-fill-apply",
        ))
        self.assertEqual(apply_call[-1], 42)

    async def test_schema_rejects_invalid_arguments(self):
        base = self.arguments()
        invalid = (
            {"operation_id": ""},
            {"operation_id": 1},
            {"deck": True},
            {"deck": 0},
            {"part_ids": []},
            {"part_ids": [1, 1]},
            {"part_ids": [True]},
            {"part_ids": list(range(1, 102))},
            {"max_diameter": 0},
            {"max_diameter": True},
            {"max_diameter": "12.5"},
            {"max_diameter": float("inf")},
            {"max_diameter": float("nan")},
            {"exclude_feature_ids": [1, 1]},
            {"exclude_feature_ids": [0]},
            {"exclude_feature_ids": [True]},
            {"exclude_feature_ids": list(range(1, 102))},
            {"ttl_seconds": True},
            {"ttl_seconds": 86401},
            {"action": "check"},
            {"expected_plan_sha256": "A" * 64},
            {"expected_plan_sha256": "a" * 63},
            {"backup_path": r"relative\hole-fill.ansa"},
            {"backup_path": r"C:\fixtures\hole-fill.txt"},
            {"unexpected": True},
        )
        for changed in invalid:
            with self.subTest(changed=changed), self.assertRaises(ToolError):
                await self.server.call_tool("ansa_hole_fill", {**base, **changed})

        self.assertEqual(self.submitted, [])

    async def test_plan_apply_guards_do_not_submit(self):
        base = self.arguments()
        rejected = (
            {**base, "expected_plan_sha256": "a" * 64},
            {**base, "backup_path": r"C:\fixtures\hole-fill-backup.ansa"},
            {**base, "action": "apply"},
            {
                **base,
                "action": "apply",
                "expected_plan_sha256": "a" * 64,
            },
            {
                **base,
                "action": "apply",
                "backup_path": r"C:\fixtures\hole-fill-backup.ansa",
            },
        )
        for arguments in rejected:
            response = await self.server.call_tool("ansa_hole_fill", arguments)
            self.assertTrue(response.isError, response)
            self.assertEqual(
                response.structuredContent["error"]["code"],
                "HOLE_FILL_REJECTED",
            )
        self.assertEqual(self.submitted, [])

    async def test_public_registration_and_readback_contract(self):
        tools = await create_server(object()).list_tools()
        tool = next(tool for tool in tools if tool.name == "ansa_hole_fill")

        self.assertEqual(tool.inputSchema["properties"]["action"]["default"], "plan")
        for text in (
            "HOLE 2D",
            "Diam./Size",
            "连接孔",
            "邻近孔",
            "不生成 FE",
            "独立回读",
            "Batch",
        ):
            self.assertIn(text, tool.description)


if __name__ == "__main__":
    unittest.main()
