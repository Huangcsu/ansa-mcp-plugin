"""Tool sets for MCP frontends that serve a particular ANSA workflow."""

from mcp.server.fastmcp import FastMCP


COMMON_TOOLS = frozenset({
    "ansa_connection_status",
    "ansa_model_snapshot",
    "ansa_model_summary",
    "ansa_model_inspect",
    "ansa_entity_find",
    "ansa_entity_list",
    "ansa_entity_get",
    "ansa_model_open",
    "ansa_model_save",
    "ansa_model_export",
    "ansa_task_query",
    "ansa_task_cancel",
    "ansa_task_list",
    "ansa_model_features_recognize",
    "ansa_geometry_features",
    "ansa_mesh_evidence_page",
    "ansa_mesh_quality_report",
    "ansa_mesh_quality_page",
    "ansa_mesh_quality_locate",
    "ansa_mesh_quality_repair",
})

_OPTIONAL_FEATURE_READ_TOOLS = frozenset({
    "ansa_model_features_status",
    "ansa_model_features_list",
})

_MESH_TOOLS = frozenset({
    "ansa_check_run",
    "ansa_mesh_faces",
    "ansa_mesh_scope_read",
    "ansa_mesh_freeze",
    "ansa_mesh_intersections",
    "ansa_mesh_seed_plan",
    "ansa_mesh_seed_read",
    "ansa_mesh_seed_apply",
})

_GEOMETRY_TOOLS = frozenset({
    "ansa_model_import",
    "ansa_geometry_select",
    "ansa_geometry_preview",
    "ansa_geometry_delete",
    "ansa_geometry_boundary_prepare",
    "ansa_geometry_partition_plan",
    "ansa_geometry_partition_apply",
    "ansa_hole_fill",
})

_SURFACE_MESH_TOOLS = frozenset({
    "ansa_batchmesh_shell",
    "ansa_batchmesh_session_create",
    "ansa_batchmesh_session",
    "ansa_batchmesh_run",
    "ansa_feature_treatment",
    "ansa_mesh_settings",
    "ansa_mesh_delete",
    "ansa_mesh_check",
    "ansa_mesh_penetrations",
})

_VOLUME_MESH_TOOLS = frozenset({
    "ansa_mesh_volume",
    "ansa_mesh_hex_map",
    "ansa_mesh_cad_map",
    "ansa_mesh_map_block_inspect",
    "ansa_mesh_map_block_prepare",
    "ansa_mesh_map_blocks_prepare",
    "ansa_mesh_map_block_caps",
    "ansa_mesh_map_block_fill",
    "ansa_mesh_annular_source_prepare",
    "ansa_geometry_sweep_candidates",
    "ansa_mesh_block_plan",
    "ansa_mesh_source_audit",
    "ansa_mesh_sweep_prepare",
    "ansa_mesh_sweep",
    "ansa_mesh_interface_audit",
})

TOOL_PROFILES = {
    "full": None,
    "geometry": COMMON_TOOLS | _GEOMETRY_TOOLS,
    "surface-mesh": COMMON_TOOLS | _MESH_TOOLS | _SURFACE_MESH_TOOLS,
    "volume-mesh": COMMON_TOOLS | _MESH_TOOLS | _VOLUME_MESH_TOOLS,
}


def apply_tool_profile(server: FastMCP, profile: str) -> None:
    """Filter the registry before serving tools/list or tools/call."""
    active = TOOL_PROFILES[profile]
    if active is None:
        return

    # FastMCP's public list_tools is async. Startup needs the same registry
    # synchronously, before serving, including when called from an async client.
    registered = {tool.name for tool in server._tool_manager.list_tools()}
    active = active | (_OPTIONAL_FEATURE_READ_TOOLS & registered)
    if profile == "surface-mesh":
        remesh_tool = "ansa_mesh_surface_remesh"
        if remesh_tool not in registered:
            remesh_tool = "ansa_mesh_surface"
        active = active | {remesh_tool}
    missing = active - registered
    if missing:
        raise RuntimeError(f"Tool profile {profile!r} contains unregistered tools: {', '.join(sorted(missing))}")
    for name in registered - active:
        server.remove_tool(name)
