"""Schema and submission contracts for native Feature recognition."""

import unittest

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_plugin.mcp.model_features import register
from ansa_mcp_plugin.mcp.schemas import ToolResult
from ansa_mcp_shared.operations import READ_ONLY_TOOLS, TASK_TOOLS, writes_model


class ModelFeaturesSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_and_list_schema_and_exact_submission(self):
        submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            submitted.append((
                tool,
                params,
                operation_id,
                expected_target,
                expected_model,
                ttl,
            ))
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        server = FastMCP("model-features-read-schema")
        register(server, submit)
        status_schema = server._tool_manager.get_tool(
            "ansa_model_features_status"
        ).parameters
        list_schema = server._tool_manager.get_tool(
            "ansa_model_features_list"
        ).parameters
        self.assertIs(status_schema["additionalProperties"], False)
        self.assertIs(list_schema["additionalProperties"], False)
        self.assertEqual(set(status_schema["properties"]), {
            "operation_id",
            "expected_target",
            "expected_model",
            "deck",
            "part_ids",
            "ttl_seconds",
        })
        self.assertEqual(set(list_schema["properties"]), {
            "operation_id",
            "expected_target",
            "expected_model",
            "deck",
            "part_ids",
            "feature_types",
            "fields",
            "offset",
            "limit",
            "ttl_seconds",
            "include_contents",
            "expected_snapshot_sha256",
        })
        self.assertEqual(status_schema["properties"]["operation_id"]["minLength"], 1)
        self.assertEqual(status_schema["properties"]["operation_id"]["maxLength"], 128)
        self.assertEqual(status_schema["properties"]["deck"]["minimum"], 1)
        self.assertEqual(status_schema["properties"]["part_ids"]["minItems"], 1)
        self.assertEqual(status_schema["properties"]["part_ids"]["maxItems"], 100)
        self.assertEqual(
            status_schema["properties"]["part_ids"]["items"]["minimum"],
            1,
        )
        self.assertEqual(
            status_schema["properties"]["ttl_seconds"]["default"],
            300,
        )
        feature_types_schema = list_schema["properties"]["feature_types"]["anyOf"][0]
        fields_schema = list_schema["properties"]["fields"]["anyOf"][0]
        self.assertEqual(feature_types_schema["minItems"], 1)
        self.assertEqual(feature_types_schema["maxItems"], 32)
        self.assertEqual(fields_schema["maxItems"], 32)
        self.assertEqual(list_schema["properties"]["offset"]["default"], 0)
        self.assertEqual(list_schema["properties"]["limit"]["default"], 100)
        self.assertEqual(
            list_schema["properties"]["limit"]["maximum"],
            200,
        )
        self.assertIs(
            list_schema["properties"]["include_contents"]["default"],
            False,
        )
        snapshot_schema = list_schema["properties"][
            "expected_snapshot_sha256"
        ]["anyOf"][0]
        self.assertEqual(snapshot_schema["type"], "string")
        self.assertEqual(snapshot_schema["pattern"], r"^[0-9a-f]{64}$")

        common = {
            "operation_id": "features-list",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 3,
            },
            "expected_model": {"epoch": 8},
            "deck": 1,
            "part_ids": [4, 2],
        }
        status_args = {**common, "operation_id": "features-status"}
        list_args = {
            **common,
            "feature_types": ["HOLE 2D", "FILLET"],
            "fields": [],
            "offset": 7,
            "limit": 25,
            "ttl_seconds": 41,
        }
        contents_args = {
            **list_args,
            "operation_id": "features-list-contents",
            "include_contents": True,
            "expected_snapshot_sha256": "b" * 64,
        }

        await server.call_tool("ansa_model_features_status", status_args)
        await server.call_tool("ansa_model_features_list", list_args)
        await server.call_tool("ansa_model_features_list", contents_args)

        status_call, list_call, contents_call = submitted
        self.assertEqual(status_call[:3], (
            "model_features_status",
            {"deck": 1, "part_ids": [4, 2]},
            "features-status",
        ))
        self.assertEqual(status_call[-1], 300)
        self.assertEqual(list_call[:3], (
            "model_features_list",
            {
                "deck": 1,
                "part_ids": [4, 2],
                "feature_types": ["HOLE 2D", "FILLET"],
                "fields": [],
                "offset": 7,
                "limit": 25,
            },
            "features-list",
        ))
        self.assertEqual(list_call[-1], 41)
        self.assertEqual(contents_call[:3], (
            "model_features_list",
            {
                "deck": 1,
                "part_ids": [4, 2],
                "feature_types": ["HOLE 2D", "FILLET"],
                "fields": [],
                "offset": 7,
                "limit": 25,
                "include_contents": True,
                "expected_snapshot_sha256": "b" * 64,
            },
            "features-list-contents",
        ))

        invalid_status = (
            {"operation_id": 1},
            {"deck": True},
            {"part_ids": "all"},
            {"part_ids": "visible"},
            {"part_ids": [True]},
            {"part_ids": [1, 1]},
            {"ttl_seconds": True},
            {"ttl_seconds": 86401},
            {"recognize": True},
        )
        for changed in invalid_status:
            with self.subTest(tool="status", changed=changed), self.assertRaises(
                ToolError
            ):
                await server.call_tool(
                    "ansa_model_features_status",
                    {**status_args, **changed},
                )

        invalid_list = (
            {"feature_types": []},
            {"feature_types": ["FACE", "FACE"]},
            {"feature_types": ["   "]},
            {"fields": "Id"},
            {"fields": ["Id", "Id"]},
            {"offset": -1},
            {"limit": True},
            {"limit": 201},
            {"include_contents": 1},
            {"include_contents": True, "expected_snapshot_sha256": "A" * 64},
            {"include_contents": True, "expected_snapshot_sha256": "b" * 63},
            {"include_geometry": True},
            {"relation_pairs": []},
            {"thickness_probes": []},
            {"clear": True},
            {"update": True},
        )
        for changed in invalid_list:
            with self.subTest(tool="list", changed=changed), self.assertRaises(
                ToolError
            ):
                await server.call_tool(
                    "ansa_model_features_list",
                    {**list_args, **changed},
                )

        rejected = await server.call_tool(
            "ansa_model_features_list",
            {**list_args, "expected_snapshot_sha256": "b" * 64},
        )
        self.assertTrue(rejected.isError, rejected)
        self.assertEqual(
            rejected.structuredContent["error"]["code"],
            "MODEL_FEATURES_LIST_REJECTED",
        )
        self.assertEqual(len(submitted), 3)

    async def test_main_registration_and_read_only_classification(self):
        tools = await create_server(object()).list_tools()
        names = {tool.name for tool in tools}
        self.assertTrue({
            "ansa_model_features_status",
            "ansa_model_features_list",
            "ansa_model_features_recognize",
        } <= names)
        self.assertTrue({
            "model_features_status",
            "model_features_list",
            "model_features_recognize_plan",
        } <= READ_ONLY_TOOLS)
        self.assertTrue({
            "model_features_status",
            "model_features_list",
            "model_features_recognize_plan",
            "model_features_recognize",
        } <= TASK_TOOLS)
        self.assertFalse(writes_model("model_features_status"))
        self.assertFalse(writes_model("model_features_list"))
        self.assertFalse(writes_model("model_features_recognize_plan"))
        self.assertTrue(writes_model("model_features_recognize"))

    async def test_recognize_plan_and_apply_submission(self):
        submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            submitted.append((tool, params, operation_id, expected_target, expected_model, ttl))
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        server = FastMCP("model-features-recognize-schema")
        register(server, submit)
        recognize_schema = server._tool_manager.get_tool("ansa_model_features_recognize").parameters
        self.assertIs(recognize_schema["additionalProperties"], False)
        self.assertEqual(recognize_schema["properties"]["action"]["default"], "plan")
        self.assertEqual(recognize_schema["properties"]["input_kind"]["default"], "cad")
        self.assertEqual(recognize_schema["properties"]["ttl_seconds"]["default"], 300)
        parameters_schema = recognize_schema["$defs"]["RecognitionParameters"]
        self.assertIs(parameters_schema["additionalProperties"], False)
        from ansa_mcp_shared.feature_recognition import RECOGNITION_OPTIONS

        self.assertEqual(
            set(parameters_schema["properties"]),
            {name for options in RECOGNITION_OPTIONS.values() for name in options},
        )

        common = {
            "operation_id": "recognize-plan",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 4,
            },
            "expected_model": {"epoch": 9},
            "deck": 1,
            "part_ids": [7, 3],
        }
        plan_args = {
            **common,
            "feature_types": ["FILLET", "HOLE 2D"],
            "parameters": {
                "fillet_max_radius": 2.5,
                "fillet_min_angle": 20.0,
                "hole_max_diameter": 8.0,
            },
        }
        apply_args = {
            **common,
            "operation_id": "recognize-apply",
            "feature_types": ["CHAMFER"],
            "parameters": {
                "chamfer_max_width": 1.5,
                "chamfer_min_angle": 30.0,
                "chamfer_max_angle": 150.0,
            },
            "action": "apply",
            "expected_plan_sha256": "a" * 64,
            "backup_path": r"C:\fixtures\recognize-backup.ansa",
            "ttl_seconds": 45,
        }

        await server.call_tool("ansa_model_features_recognize", plan_args)
        await server.call_tool("ansa_model_features_recognize", apply_args)

        plan_call, apply_call = submitted
        self.assertEqual(plan_call[:3], (
            "model_features_recognize_plan",
            {
                "deck": 1,
                "part_ids": [7, 3],
                "feature_types": ["FILLET", "HOLE 2D"],
                "parameters": {
                    "fillet_max_radius": 2.5,
                    "fillet_min_angle": 20.0,
                    "hole_max_diameter": 8.0,
                },
            },
            "recognize-plan",
        ))
        self.assertEqual(apply_call[:3], (
            "model_features_recognize",
            {
                "deck": 1,
                "part_ids": [7, 3],
                "feature_types": ["CHAMFER"],
                "parameters": {
                    "chamfer_max_width": 1.5,
                    "chamfer_min_angle": 30.0,
                    "chamfer_max_angle": 150.0,
                },
                "expected_plan_sha256": "a" * 64,
                "backup_path": r"C:\fixtures\recognize-backup.ansa",
            },
            "recognize-apply",
        ))
        self.assertEqual(plan_call[-1], 300)
        self.assertEqual(apply_call[-1], 45)
        await server.call_tool("ansa_model_features_recognize", {
            **common, "operation_id": "recognize-3d-hole", "modelling": "Solid",
            "feature_types": ["HOLE 3D"], "parameters": {},
        })
        self.assertEqual(submitted[-1][:3], (
            "model_features_recognize_plan",
            {"deck": 1, "part_ids": [7, 3], "feature_types": ["HOLE 3D"],
             "modelling": "Solid", "parameters": {}},
            "recognize-3d-hole",
        ))
        await server.call_tool("ansa_model_features_recognize", {
            **common, "operation_id": "recognize-shell-rib", "modelling": "Shell",
            "feature_types": ["RIB 2D"], "parameters": {}, "input_kind": "shell_mesh",
        })
        self.assertEqual(submitted[-1][:3], (
            "model_features_recognize_plan",
            {"deck": 1, "part_ids": [7, 3], "feature_types": ["RIB 2D"],
             "modelling": "Shell", "input_kind": "shell_mesh", "parameters": {}},
            "recognize-shell-rib",
        ))

    async def test_recognize_rejects_risky_parameter_combinations(self):
        submitted = []

        def submit(*args):
            submitted.append(args)
            raise AssertionError("rejected input must not reach submit")

        server = FastMCP("model-features-recognize-rejected")
        register(server, submit)
        base = {
            "operation_id": "recognize-rejected",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 1,
            },
            "expected_model": {"epoch": 1},
            "deck": 1,
            "part_ids": [1],
            "feature_types": ["FILLET"],
            "parameters": {
                "fillet_max_radius": 1.0,
                "fillet_min_angle": 10.0,
            },
        }

        schema_invalid = (
            {"feature_types": ["FILLET", "FILLET"]},
            {"feature_types": ["UNKNOWN"]},
            {"parameters": {
                "fillet_max_radius": 1.0,
                "fillet_min_angle": 10.0,
                "unknown": 1.0,
            }},
            {"parameters": {
                "fillet_max_radius": True,
                "fillet_min_angle": 10.0,
            }},
            {"parameters": {
                "fillet_max_radius": "1.0",
                "fillet_min_angle": 10.0,
            }},
            {"parameters": {
                "fillet_max_radius": float("inf"),
                "fillet_min_angle": 10.0,
            }},
            {"parameters": {
                "fillet_max_radius": 1.0,
                "fillet_min_angle": 180.0,
            }},
        )
        for changed in schema_invalid:
            with self.subTest(changed=changed), self.assertRaises(ToolError):
                await server.call_tool("ansa_model_features_recognize", {**base, **changed})

        rejected = (
            {**base, "parameters": {"fillet_max_radius": 1.0}},
            {**base, "parameters": {
                "fillet_max_radius": 1.0,
                "fillet_min_angle": 10.0,
                "chamfer_max_width": 1.0,
            }},
            {**base, "backup_path": r"C:\fixtures\should-not-write.ansa"},
            {**base, "action": "apply"},
            {**base, "modelling": "Shell", "input_kind": "shell_mesh"},
        )
        for arguments in rejected:
            response = await server.call_tool("ansa_model_features_recognize", arguments)
            self.assertTrue(response.isError, response)
            self.assertEqual(
                response.structuredContent["error"]["code"],
                "MODEL_FEATURES_RECOGNIZE_REJECTED",
            )
        self.assertEqual(submitted, [])


if __name__ == "__main__":
    unittest.main()
