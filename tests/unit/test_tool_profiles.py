"""Check the public tools exposed by each ANSA MCP frontend."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_plugin.mcp.tool_profiles import COMMON_TOOLS, TOOL_PROFILES


class ToolProfileTests(IsolatedAsyncioTestCase):
    async def test_profile_catalogues_reuse_shared_tools_and_original_schemas(self):
        full = {tool.name: tool for tool in await create_server(None).list_tools()}
        self.assertIn("ansa_script_execute", full)
        surface_entries = {"ansa_mesh_surface", "ansa_mesh_surface_remesh"} & full.keys()
        self.assertIn("ansa_mesh_surface_remesh", surface_entries)
        feature_reads = {"ansa_model_features_status", "ansa_model_features_list"} & full.keys()
        expected_by_profile = {
            "geometry": {"ansa_model_import", "ansa_hole_fill", "ansa_geometry_partition_apply", "ansa_cad_partition"},
            "surface-mesh": {"ansa_batchmesh_shell", "ansa_mesh_seed_read"} | surface_entries,
            "volume-mesh": {"ansa_mesh_volume", "ansa_mesh_map_block_fill", "ansa_mesh_seed_read"},
        }
        quality_tools = {
            "ansa_mesh_quality_report", "ansa_mesh_quality_page",
            "ansa_mesh_quality_locate", "ansa_mesh_quality_repair",
        }
        self.assertLessEqual(quality_tools, COMMON_TOOLS)
        specialised_tools = set().union(*expected_by_profile.values()) - {"ansa_mesh_seed_read"}

        for profile, required in expected_by_profile.items():
            with self.subTest(profile=profile):
                tools = await create_server(None, tool_profile=profile).list_tools()
                names = {tool.name for tool in tools}
                self.assertEqual(len(tools), len(names))
                selected = TOOL_PROFILES[profile] | feature_reads
                if profile == "surface-mesh":
                    selected = selected | surface_entries
                self.assertEqual(names, selected)
                self.assertLessEqual(COMMON_TOOLS | required, names)
                self.assertEqual(names & specialised_tools, required & specialised_tools)
                self.assertNotIn("ansa_script_execute", names)
                self.assertTrue(all(tool == full[tool.name] for tool in tools))

    async def test_out_of_profile_call_cannot_reach_backend(self):
        service = Mock()
        service.status.return_value = {}
        server = create_server(service, tool_profile="geometry")

        with self.assertRaisesRegex(ToolError, "Unknown tool: ansa_batchmesh_shell"):
            await server.call_tool("ansa_batchmesh_shell", {})
        self.assertEqual(service.mock_calls, [])

        await server.call_tool("ansa_connection_status", {})
        service.status.assert_called_once_with()
