"""Contract and shape checks for read-only STEP symmetry preflight."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansa_mcp_plugin.cad_partition_worker import _difference_result, symmetry


class CadPartitionSymmetryContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_tool_exposes_read_only_symmetry_action(self):
        from ansa_mcp_plugin.__main__ import create_server

        tools = await create_server(None).list_tools()
        tool = next(item for item in tools if item.name == "ansa_cad_partition")
        schema = tool.inputSchema

        self.assertEqual(
            set(schema["properties"]["action"]["enum"]),
            {"preview", "export", "symmetry"},
        )
        self.assertIn("symmetry_candidates", schema["properties"])
        self.assertNotIn("cuts", schema.get("required", []))

    async def test_explicit_symmetry_request_reaches_the_existing_worker(self):
        from ansa_mcp_plugin.__main__ import create_server
        from ansa_mcp_plugin.mcp import cad_partition as cad_schema
        from ansa_mcp_plugin.mcp.schemas import ToolResult

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            source = Path(temp) / "source.step"
            source.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="ascii")
            server = create_server(None, cad_python=sys.executable)
            response = ToolResult(
                ok=True,
                status="checked",
                data={"status": "checked"},
            ).as_mcp()
            with patch.object(cad_schema, "_run", return_value=response) as run:
                await server.call_tool("ansa_cad_partition", {
                    "action": "symmetry",
                    "source_path": str(source),
                    "symmetry_candidates": [{
                        "kind": "mirror",
                        "origin": [0.0, 0.0, 0.0],
                        "normal": [1.0, 0.0, 0.0],
                    }],
                    "discover_symmetry": False,
                    "linear_tolerance_mm": 1e-3,
                    "axis_angle_tolerance_deg": 1.0,
                })

        run.assert_called_once()
        request = run.call_args.args[3]
        self.assertEqual(request["action"], "symmetry")
        self.assertIsNone(request["cuts"])
        self.assertEqual(request["symmetry_candidates"][0]["kind"], "mirror")


@unittest.skipUnless(importlib.util.find_spec("cadquery"), "CadQuery is an external optional runtime")
class CadPartitionSymmetryShapeTests(unittest.TestCase):
    def setUp(self):
        import cadquery as cq

        self.cq = cq
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)

    def export(self, shape, name):
        path = Path(self.temp.name) / name
        self.cq.exporters.export(shape, str(path))
        return path

    def request(self, *, linear_tolerance_mm=1e-3):
        return {
            "discover_symmetry": False,
            "linear_tolerance_mm": linear_tolerance_mm,
            "relative_volume_tolerance": 1e-8,
            "axis_angle_tolerance_deg": 1.0,
            "symmetry_candidates": [{
                "kind": "mirror",
                "origin": [0.0, 0.0, 0.0],
                "normal": [1.0, 0.0, 0.0],
            }],
        }

    def test_aabb_unchanged_hole_is_not_accepted_as_symmetric(self):
        base = self.cq.Solid.makeBox(
            10, 10, 2, self.cq.Vector(-5, -5, -1)
        )
        hole = self.cq.Solid.makeCylinder(
            1, 4, self.cq.Vector(3, 0, -2), self.cq.Vector(0, 0, 1)
        )
        asymmetric = base.cut(hole)
        base_box = base.BoundingBox()
        asymmetric_box = asymmetric.BoundingBox()
        self.assertEqual(
            (base_box.xmin, base_box.ymin, base_box.zmin,
             base_box.xmax, base_box.ymax, base_box.zmax),
            (asymmetric_box.xmin, asymmetric_box.ymin, asymmetric_box.zmin,
             asymmetric_box.xmax, asymmetric_box.ymax, asymmetric_box.zmax),
        )

        symmetric_report = symmetry(self.request(), source_path=self.export(base, "base.step"))
        asymmetric_report = symmetry(self.request(), source_path=self.export(asymmetric, "hole.step"))

        self.assertEqual(symmetric_report["candidates"][0]["status"], "symmetric")
        self.assertEqual(asymmetric_report["candidates"][0]["status"], "not_symmetric")
        match = asymmetric_report["candidates"][0]["shape_match"]
        self.assertFalse(match["within_relative_volume_budget"])
        self.assertEqual(match["left_only_result"], "closed_solids")

    def test_oversized_linear_fuzzy_tolerance_is_rejected(self):
        shape = self.cq.Solid.makeBox(
            10, 10, 2, self.cq.Vector(-5, -5, -1)
        )
        with self.assertRaisesRegex(ValueError, "too large for the visible geometry"):
            symmetry(self.request(linear_tolerance_mm=2.0), source_path=self.export(shape, "large.step"))

    def test_unclosed_boolean_residual_cannot_count_as_empty(self):
        residual = self.cq.Face.makePlane(10, 10)
        with self.assertRaisesRegex(RuntimeError, "non-closed residual"):
            _difference_result(residual)


if __name__ == "__main__":
    unittest.main()
