"""Tool sets for MCP frontends that serve a particular ANSA workflow."""

from mcp.server.fastmcp import FastMCP


COMMON_TOOLS = frozenset({
    "ansa_connection_status",
    "ansa_target_select",
    "ansa_instance_launch",
    "ansa_instance_exit",
    "ansa_model_snapshot",
    "ansa_view_capture",
    "ansa_model_summary",
    "ansa_read_batch",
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
    "ansa_mesh_mapped_surface",
    "ansa_mesh_circular",
    "ansa_mesh_interface_faces",
})

_GEOMETRY_TOOLS = frozenset({
    "ansa_geometry_remove_double", "ansa_mesh_interface_faces",
    "ansa_model_import",
    "ansa_cad_partition",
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
    "ansa_mesh_surface_remesh",
    "ansa_mesh_delete",
    "ansa_mesh_check",
    "ansa_mesh_penetrations",
})

_VOLUME_MESH_TOOLS = frozenset({
    "ansa_node_coordinates", "ansa_mesh_workflow",
    "ansa_geometry_remove_double", "ansa_mesh_regions",
    "ansa_hex_workflow",
    "ansa_cad_partition",
    "ansa_model_new",
    "ansa_model_import",
    "ansa_geometry_partition_plan",
    "ansa_geometry_partition_apply",
    "ansa_mesh_volume",
    "ansa_mesh_hex_map",
    "ansa_mesh_cad_map",
    "ansa_mesh_map_block_inspect",
    "ansa_mesh_map_block_compound",
    "ansa_mesh_solid_property",
    "ansa_mesh_map_block_prepare",
    "ansa_mesh_map_blocks_prepare",
    "ansa_mesh_map_block_caps",
    "ansa_mesh_map_block_fill",
    "ansa_mesh_map_block_rework",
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


def instructions_for(profile: str) -> str:
    """Short initialization hints for the selected catalogue, without another RPC."""
    tools = TOOL_PROFILES[profile]
    lines = [
        f"ANSA 工具组 {profile}。按模型现状选专用工具，以当前 tools/list 和参数 schema 为准。",
        "操作窗口前用 ansa_connection_status 确认目标，多窗口不明确时让用户选择。"
        "用 ansa_model_snapshot 核对 deck 和模型代次，换模后重新读取。"
        "同一只读阶段沿用上下文，续做时传 reuse_operation_ids 恢复摘要或范围，手动编辑后重新查询。",
        "同一模型的独立摘要、名称查找、实体清单和单实体读取可用 ansa_read_batch 合并，逐项检查回执。",
        "局部观察用 ansa_view_capture 的 focus 指定已显示的 FACE、SHELL 或 SOLID，核对图片遮挡和实体范围。",
        "按名称找实体用 ansa_entity_find。查询 FACE 面积、中心和方向用 "
        'ansa_model_inspect，传 action="face_properties"、options.face_ids 和 options.include_geometry=true。',
    ]
    if tools is None or "ansa_geometry_select" in tools:
        lines.append("按几何条件筛面用 ansa_geometry_select，删除预检用 ansa_geometry_preview。")
    if tools is None or "ansa_cad_partition" in tools:
        lines.append("STEP 文件试切用 ansa_cad_partition；当前模型平面切分先用 ansa_geometry_partition_plan。")
    if tools is None or "ansa_batchmesh_shell" in tools:
        lines.append("无 FE 整 Part 初划用 ansa_batchmesh_shell；已有命名 Session 用 ansa_batchmesh_run；"
                     "已有一阶壳重划用 ansa_mesh_surface_remesh；查锐边用 ansa_mesh_check。")
    if tools is None or "ansa_geometry_remove_double" in tools:
        lines.append("同界重复面先查 ansa_mesh_interface_faces，再用 ansa_geometry_remove_double 逐对预检。")
    if tools is None or "ansa_mesh_regions" in tools:
        lines.append("完整面网格共用同一 FACE 时，用 ansa_mesh_regions 检查闭合并识别体域。")
    if tools is None or "ansa_mesh_mapped_surface" in tools:
        lines.append("实心圆面 O-grid 用 ansa_mesh_circular，先核对圆弧分段及邻接范围。")
        lines.append("结构化四边形源面先查 ansa_mesh_faces 和 ansa_mesh_seed_read。"
                     "改分段用 ansa_mesh_seed_apply，改后重读；未划单 FACE Macro 保留分段映射用 ansa_mesh_mapped_surface。")
        lines.append("分块导入后用 ansa_mesh_interface_faces，传 face_blocks 与 target_length 协调分段并检查已有铺网侧。")
    if tools is None or "ansa_mesh_map_block_inspect" in tools:
        lines.append("NASTRAN 缺少实体属性用 ansa_mesh_solid_property。"
                     "矩形拼接复合端盖单块先用 ansa_mesh_map_block_compound 做计划。")
        lines.append("已有 MapBlock 冻结或填充前用 ansa_mesh_map_block_inspect 核对端盖和侧面，填充后用 ansa_mesh_interface_audit(volume_ids) 检查公共面；"
                     "已有源壳直扫用 ansa_mesh_sweep，多块先用 ansa_mesh_sweep_prepare。")
    lines.extend((
        "质量检查用 ansa_mesh_quality_report，定位与修复分别授权。支持 plan/apply 时先读计划，再按契约备份并应用。",
        "任务待定或失败时检查 recovery，next_call 仅供只读核对。用原编号 ansa_task_query，"
        "核对后仍未知就停止并回读，禁止换键重放。批量结果逐项处理。",
    ))
    return "\n".join(lines)


def apply_tool_profile(server: FastMCP, profile: str) -> None:
    """Filter the registry before serving tools/list or tools/call."""
    active = TOOL_PROFILES[profile]
    if active is None:
        return

    # FastMCP's public list_tools is async. Startup needs the same registry
    # synchronously, before serving, including when called from an async client.
    registered = {tool.name for tool in server._tool_manager.list_tools()}
    active = active | (_OPTIONAL_FEATURE_READ_TOOLS & registered)
    missing = active - registered
    if missing:
        raise RuntimeError(f"Tool profile {profile!r} contains unregistered tools: {', '.join(sorted(missing))}")
    for name in registered - active:
        server.remove_tool(name)
