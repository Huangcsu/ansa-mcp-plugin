"""Schema, routing and release contracts for existing-shell surface remeshing."""

from contextlib import nullcontext
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError

import ansa_mcp_bridge.operations as bridge_operations
from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_plugin.backend.scheduler import TaskScheduler
from ansa_mcp_plugin.mcp.meshing import SurfaceRemeshOptions, register
from ansa_mcp_plugin.mcp.schemas import ToolResult
from ansa_mcp_shared.operations import READ_ONLY_TOOLS, TASK_TOOLS, writes_model


class SurfaceRemeshSchemaTests(unittest.IsolatedAsyncioTestCase):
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

        self.server = FastMCP("surface-remesh-schema")
        register(self.server, submit)

    def args(self):
        return {
            "operation_id": "surface-remesh",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 7,
            },
            "expected_model": {"epoch": 11},
            "faces": [{
                "id": 11,
                "expected_fields": {"PID": 7, "Frozen": "NO"},
                "expected_macro_id": 101,
                "expected_shell_ids": [201, 202],
            }],
        }

    def remesh(self):
        return {
            "algorithm": "FREE",
            "element_type": "quad",
            "element_order": "1st Order",
            "boundary_policy": "preserve",
            "target_length": 2.5,
            "expected_scope_sha256": "a" * 64,
            "expected_seed_snapshot_sha256": "b" * 64,
            "backup_path": r"F:\backups\surface-remesh.ansa",
        }

    def test_remesh_options_are_strict_complete_and_require_mapped_quad(self):
        remesh = self.remesh()
        validated = SurfaceRemeshOptions.model_validate(remesh)
        self.assertEqual(validated.model_dump(), remesh)
        self.assertIs(SurfaceRemeshOptions.model_config["extra"], "forbid")
        self.assertIs(SurfaceRemeshOptions.model_config["strict"], True)

        schema = SurfaceRemeshOptions.model_json_schema()
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(schema["required"]), set(remesh))
        self.assertEqual(set(schema["properties"]), set(remesh))

        invalid = (
            {**remesh, "algorithm": "free"},
            {**remesh, "element_type": "beam"},
            {**remesh, "element_order": "2nd Order"},
            {**remesh, "boundary_policy": "relax"},
            {**remesh, "target_length": True},
            {**remesh, "target_length": "2.5"},
            {**remesh, "target_length": 0.0},
            {**remesh, "target_length": float("inf")},
            {**remesh, "expected_scope_sha256": "A" * 64},
            {**remesh, "expected_scope_sha256": "a" * 63},
            {**remesh, "expected_seed_snapshot_sha256": "B" * 64},
            {**remesh, "expected_seed_snapshot_sha256": "b" * 63},
            {**remesh, "backup_path": ""},
            {**remesh, "backup_path": 7},
            {**remesh, "unexpected": True},
            {**remesh, "algorithm": "mapped", "element_type": "mixed"},
            {**remesh, "algorithm": "mapped", "element_type": "tria"},
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                SurfaceRemeshOptions.model_validate(value)
        for field in remesh:
            value = dict(remesh)
            del value[field]
            with self.subTest(missing=field), self.assertRaises(ValidationError):
                SurfaceRemeshOptions.model_validate(value)

    async def test_new_mode_forwards_only_complete_faces_remesh_and_deck(self):
        remesh = self.remesh()
        args = {
            **self.args(),
            "method": "remesh_existing",
            "deck": 3,
            "remesh": remesh,
            "ttl_seconds": 41,
        }

        result = await self.server.call_tool("ansa_mesh_surface_remesh", args)

        self.assertFalse(result.isError)
        self.assertEqual(len(self.submitted), 1)
        tool, params, operation_id, target, model, ttl = self.submitted[0]
        self.assertEqual(tool, "mesh_surface_remesh")
        self.assertEqual(params, {
            "deck": 3,
            "faces": args["faces"],
            "remesh": remesh,
        })
        self.assertEqual(operation_id, "surface-remesh")
        self.assertEqual(target.model_dump(), args["expected_target"])
        self.assertEqual(model.model_dump(), args["expected_model"])
        self.assertEqual(ttl, 41)

    async def test_remesh_by_length_forwards_explicit_payload(self):
        backup = str(Path.cwd() / "surface-remesh-by-length.ansa")
        args = {
            **self.args(),
            "method": "remesh_by_length",
            "deck": 1,
            "target_length": 2.5,
            "element_type": "mixed",
            "backup_path": backup,
            "ttl_seconds": 42,
        }

        result = await self.server.call_tool("ansa_mesh_surface_remesh", args)

        self.assertFalse(result.isError)
        self.assertEqual(len(self.submitted), 1)
        tool, params, operation_id, target, model, ttl = self.submitted[0]
        self.assertEqual(tool, "mesh_surface")
        self.assertEqual(params, {
            "deck": 1,
            "method": "remesh_by_length",
            "faces": args["faces"],
            "target_length": 2.5,
            "element_type": "mixed",
            "backup_path": backup,
        })
        self.assertEqual(operation_id, "surface-remesh")
        self.assertEqual(target.model_dump(), args["expected_target"])
        self.assertEqual(model.model_dump(), args["expected_model"])
        self.assertEqual(ttl, 42)

    async def test_remesh_by_length_rejects_missing_backup(self):
        args = {
            **self.args(),
            "method": "remesh_by_length",
            "deck": 1,
            "target_length": 2.5,
            "element_type": "quad",
        }

        result = await self.server.call_tool("ansa_mesh_surface_remesh", args)

        self.assertTrue(result.isError)
        self.assertEqual(
            result.structuredContent["error"]["code"],
            "MESH_SURFACE_REJECTED",
        )
        self.assertIn("backup_path", result.structuredContent["error"]["message"])
        self.assertEqual(self.submitted, [])

    async def test_initial_modes_and_empty_faces_do_not_submit(self):
        base = {**self.args(), "deck": 1}
        for method in ("length", "mapped_existing_seeds"):
            with self.subTest(method=method), self.assertRaises(ToolError):
                await self.server.call_tool("ansa_mesh_surface_remesh", {
                    **base, "method": method,
                })

        result = await self.server.call_tool("ansa_mesh_surface_remesh", {
            **base,
            "method": "remesh_existing",
            "faces": [{**base["faces"][0], "expected_shell_ids": []}],
            "remesh": self.remesh(),
        })
        self.assertTrue(result.isError)
        self.assertIn("ansa_batchmesh_run", result.structuredContent["error"]["message"])
        self.assertEqual(self.submitted, [])

    async def test_remesh_mode_rejects_missing_required_and_mixed_outer_fields(self):
        base = {
            **self.args(),
            "method": "remesh_existing",
            "deck": 1,
            "remesh": self.remesh(),
        }
        invalid = (
            {**base, "remesh": None},
            {**base, "target_length": 2.5},
            {**base, "backup_path": str(Path.cwd() / "backup.ansa")},
            {**base, "element_type": "quad"},
        )

        for changed in invalid:
            with self.subTest(changed=changed):
                result = await self.server.call_tool("ansa_mesh_surface_remesh", changed)
                self.assertTrue(result.isError)
                self.assertEqual(
                    result.structuredContent["error"]["code"],
                    "MESH_SURFACE_REJECTED",
                )

        for invalid_deck in (True, None, 0):
            with self.subTest(invalid_deck=invalid_deck), self.assertRaises(ToolError):
                await self.server.call_tool("ansa_mesh_surface_remesh", {
                    **base, "deck": invalid_deck,
                })
        with self.assertRaises(ToolError):
            await self.server.call_tool("ansa_mesh_surface_remesh", {**base, "seed_scope": {}})
        with self.assertRaises(ToolError):
            await self.server.call_tool("ansa_mesh_surface_remesh", {
                **base,
                "remesh": {
                    **self.remesh(),
                    "algorithm": "mapped",
                    "element_type": "tria",
                },
            })
        self.assertEqual(self.submitted, [])

    async def test_registration_write_classification_and_actual_bridge_module_dispatch(self):
        tools = await create_server(object()).list_tools()
        by_name = {tool.name: tool for tool in tools}
        self.assertNotIn("ansa_mesh_surface", by_name)
        self.assertIn("ansa_batchmesh_run", by_name)
        schema = by_name["ansa_mesh_surface_remesh"].inputSchema
        self.assertEqual(set(schema["properties"]["method"]["enum"]), {
            "remesh_existing", "remesh_by_length",
        })
        self.assertIn("method", schema["required"])
        self.assertNotIn("seed_scope", schema["properties"])

        self.assertIn("mesh_surface_remesh", TASK_TOOLS)
        self.assertNotIn("mesh_surface_remesh", READ_ONLY_TOOLS)
        self.assertTrue(writes_model("mesh_surface_remesh"))

        project_root = Path(__file__).resolve().parents[2]
        script_path = project_root / "scripts" / "stage_native_release.py"
        spec = importlib.util.spec_from_file_location("stage_native_release_for_test", script_path)
        stage_native_release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stage_native_release)
        self.assertIn(
            "ansa_mcp_bridge/operations/surface_remesh.py",
            stage_native_release.SOURCE_FILES,
        )

        result = {"routed": True}
        params = {"deck": 1, "faces": [], "remesh": {}}
        state = types.SimpleNamespace(assert_main=Mock())
        with patch.dict(sys.modules, {
            "ansa": types.SimpleNamespace(base=object(), constants=object()),
        }):
            from ansa_mcp_bridge.operations import meshing, surface_remesh

            with patch.object(surface_remesh, "execute", return_value=result) as dispatch:
                self.assertIs(bridge_operations.execute(state, "mesh_surface_remesh", params), result)
            dispatch.assert_called_once_with(state, "mesh_surface_remesh", params)

            with patch.object(meshing, "execute", return_value=result) as dispatch:
                for first_mesh in ({}, {"method": "length"}, {"method": "mapped_existing_seeds"}):
                    with self.subTest(first_mesh=first_mesh), self.assertRaisesRegex(
                        ValueError, "ansa_batchmesh_run",
                    ):
                        bridge_operations.execute(state, "mesh_surface", first_mesh)
                length_remesh = {"deck": 1, "method": "remesh_by_length"}
                self.assertIs(bridge_operations.execute(state, "mesh_surface", length_remesh), result)
            dispatch.assert_called_once_with(state, "mesh_surface", length_remesh)

    def test_scheduler_rejects_retired_requests_but_returns_existing_receipts(self):
        scheduler = TaskScheduler()
        scheduler._lock = nullcontext()
        scheduler.tasks = Mock()
        scheduler.tasks.lookup.return_value = None
        scheduler.model_snapshot = Mock()
        scheduler.closed = scheduler.dispatch_blocked = False
        args = self.args()
        retired = ("mesh_surface", {"target_length": 5}, args["operation_id"],
                   args["expected_target"], args["expected_model"])

        with self.assertRaisesRegex(ValueError, "ansa_batchmesh_run"):
            scheduler.submit_task(*retired)

        existing = {"task_id": "prior-initial-mesh", "state": "succeeded"}
        scheduler.tasks.lookup.return_value = existing
        self.assertIs(scheduler.submit_task(*retired), existing)
        scheduler.model_snapshot.assert_not_called()
        scheduler.tasks.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
