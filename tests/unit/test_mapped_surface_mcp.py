from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_plugin.mcp.schemas import ToolResult
from ansa_mcp_plugin.mcp.structured_meshing import register


class MappedSurfaceMcpTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.submit = Mock(return_value=ToolResult(ok=True, status="queued").as_mcp())
        self.server = FastMCP("mapped-surface-schema")
        register(self.server, self.submit, None)
        self.args = {
            "operation_id": "mapped-surface",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 1,
            },
            "expected_model": {"epoch": 1},
            "deck": 1,
            "faces": [{
                "id": 11,
                "expected_fields": {"PID": 7, "Frozen": "NO"},
                "expected_macro_id": 101,
                "expected_shell_ids": [],
            }],
            "seed_scope": {
                "face_ids": [11, 12],
                "cons_ids": [31, 32, 33, 34],
                "expected_seed_snapshot_sha256": "a" * 64,
                "backup_path": str(Path.cwd() / "before-map.ansa"),
            },
        }

    async def test_forward_explicit_scope_and_fixed_quad_method(self):
        result = await self.server.call_tool("ansa_mesh_mapped_surface", self.args)

        self.assertFalse(result.isError)
        tool, params, op, target, model, ttl = self.submit.call_args.args
        self.assertEqual(tool, "mesh_mapped_surface")
        self.assertEqual(params, {
            "deck": self.args["deck"],
            "faces": self.args["faces"],
            "seed_scope": self.args["seed_scope"],
            "method": "mapped_existing_seeds",
            "element_type": "quad",
        })
        self.assertEqual(op, self.args["operation_id"])
        self.assertEqual(target.model_dump(), self.args["expected_target"])
        self.assertEqual(model.model_dump(), self.args["expected_model"])
        self.assertEqual(ttl, 300)

    async def test_reject_invalid_scope_and_legacy_arguments_before_submission(self):
        invalid_scopes = (
            {"face_ids": [11, 11]},
            {"cons_ids": [True]},
            {"expected_seed_snapshot_sha256": "stale-format"},
            {"backup_path": "relative.ansa"},
            {"backup_path": str(Path.cwd() / "wrong.step")},
            {"unexpected": True},
        )
        for update in invalid_scopes:
            with self.subTest(seed_scope=update), self.assertRaises(ToolError):
                await self.server.call_tool("ansa_mesh_mapped_surface", {
                    **self.args, "seed_scope": {**self.args["seed_scope"], **update},
                })

        for update in (
            {"deck": None}, {"faces": []}, {"target_length": 5.0},
            {"method": "length"}, {"element_type": "tria"},
        ):
            with self.subTest(arguments=update), self.assertRaises(ToolError):
                await self.server.call_tool("ansa_mesh_mapped_surface", {
                    **self.args, **update,
                })
        self.submit.assert_not_called()
