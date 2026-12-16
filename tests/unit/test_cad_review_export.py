"""Review handoff from an isolated CAD worker, without requiring OpenCascade."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from ansa_mcp_plugin.__main__ import create_server


class CadReviewExportTests(IsolatedAsyncioTestCase):
    async def test_two_patches_share_one_review_interface_and_export_is_exclusive(self):
        def worker(*args, cwd, **kwargs):
            report = {
                "plan_sha256": "a" * 64,
                "blocks": [{"block_id": n, "center_mm": [n, 0, 0], "volume_mm3": 1}
                           for n in (1, 2)],
                "interfaces": [{"blocks": [1, 2]}, {"blocks": [1, 2]}],
                "step_readback": {"shared_topology_verified": True, "shared_face_count": 2},
            }
            (cwd / "partition.step").write_bytes(b"shared")
            (cwd / "response.json").write_text(json.dumps({"data": report}), encoding="utf-8")
            return SimpleNamespace(returncode=0)

        server = create_server(None, cad_python=sys.executable)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.step"
            source.write_bytes(b"source")
            request = dict(action="export", source_path=str(source), output_path=str(root / "part.step"),
                           cuts=[dict(kind="plane", origin=[0, 0, 0], normal=[1, 0, 0])],
                           expected_plan_sha256="a" * 64, prepare_review=True)
            with patch("ansa_mcp_plugin.mcp.cad_partition.subprocess.run", side_effect=worker):
                result = await server.call_tool("ansa_cad_partition", request)
                receipt = json.loads((root / "part.export.json").read_bytes())
                self.assertEqual(receipt, result.structuredContent)
                self.assertEqual(len(receipt["data"]["interfaces"]), 2)
                plan = json.loads((root / "part.plan.yaml").read_bytes())
                self.assertEqual([row["blocks"] for row in plan["interfaces"]], [["B01", "B02"]])
                # Same review paths, different (still unused) STEP extension.
                other = root / "part.stp"
                rejected = await server.call_tool("ansa_cad_partition", dict(request, output_path=str(other)))
                self.assertEqual(rejected.structuredContent["error"]["code"], "CAD_OUTPUT_EXISTS")
                self.assertFalse(other.exists())
