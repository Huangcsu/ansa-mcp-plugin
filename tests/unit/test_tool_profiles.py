"""Check the public tools exposed by each ANSA MCP frontend."""

import re
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_plugin.mcp.tool_profiles import COMMON_TOOLS, TOOL_PROFILES


class ToolProfileTests(IsolatedAsyncioTestCase):
    async def test_profile_catalogues_reuse_shared_tools_and_original_schemas(self):
        async def catalogue(profile):
            server = create_server(None, tool_profile=profile)
            tools = await server.list_tools()
            names = {tool.name for tool in tools}
            guide = server.instructions or ""
            self.assertIn("ansa_task_query", guide)
            for text in [guide, *(tool.description or "" for tool in tools)]:
                references = set(re.findall(r"(?<![a-zA-Z0-9_])ansa_[a-z0-9_]+", text))
                self.assertFalse(references - names, (profile, references - names))
            return tools

        full = {tool.name: tool for tool in await catalogue("full")}
        self.assertIn("ansa_script_execute", full)
        self.assertNotIn("ansa_mesh_surface", full)
        feature_reads = {"ansa_model_features_status", "ansa_model_features_list"} & full.keys()
        expected_by_profile = {
            "geometry": {"ansa_geometry_remove_double", "ansa_mesh_interface_faces", "ansa_model_import", "ansa_hole_fill", "ansa_geometry_partition_apply", "ansa_cad_partition"},
            "surface-mesh": {"ansa_mesh_circular", "ansa_batchmesh_shell", "ansa_mesh_surface_remesh",
                             "ansa_mesh_seed_read", "ansa_mesh_mapped_surface", "ansa_mesh_interface_faces"},
            "volume-mesh": {"ansa_mesh_circular", "ansa_geometry_remove_double", "ansa_mesh_regions",
                            "ansa_node_coordinates", "ansa_mesh_workflow",
                            "ansa_mesh_volume", "ansa_mesh_map_block_fill",
                            "ansa_mesh_solid_property", "ansa_mesh_map_block_compound",
                            "ansa_mesh_seed_read", "ansa_mesh_mapped_surface", "ansa_mesh_interface_faces",
                            "ansa_hex_workflow", "ansa_model_import", "ansa_cad_partition",
                            "ansa_geometry_partition_apply"},
        }
        quality_tools = {
            "ansa_mesh_quality_report", "ansa_mesh_quality_page",
            "ansa_mesh_quality_locate", "ansa_mesh_quality_repair",
        }
        self.assertLessEqual(quality_tools, COMMON_TOOLS)
        specialised_tools = set().union(*expected_by_profile.values()) - {"ansa_mesh_seed_read"}

        for profile, required in expected_by_profile.items():
            with self.subTest(profile=profile):
                tools = await catalogue(profile)
                names = {tool.name for tool in tools}
                self.assertEqual(len(tools), len(names))
                selected = TOOL_PROFILES[profile] | feature_reads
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

        result = await server.call_tool("ansa_connection_status", {})
        service.status.assert_called_once_with()
        self.assertEqual(result.structuredContent["data"]["tool_profile"], "geometry")
        self.assertIn("后端修订号缺失", result.structuredContent["warnings"][0])
