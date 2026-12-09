# MCP 工具参考

当前工作源码注册 105 个 MCP 工具。结构化网格、几何特征、受控 CONS 辅助曲线转换、原始 CONS 分段设置、有限六面 CAD Map、孔环源面准备及 MapBlock caps 设置的验收范围见[验收记录](acceptance.md)，尚未完成发行集成。工具的实际输入与输出 schema 由服务返回；下表提供能力入口，具体范围见对应参考。

## 工具组配置

使用启动参数 `--tool-profile` 选择当前 MCP 前端公开的工具。重新连接相应前端后，客户端会看到该配置的工具清单。

| 工具组 | 参数值 | 专用能力 |
| --- | --- | --- |
| Geometry | `geometry` | CAD 导入、STEP 试切与导出、FACE 筛选与删除准备、填孔、边界辅助曲线和平面切分 |
| Surface Mesh | `surface-mesh` | 整 Part 壳网格、Batch Mesh Session 与特征规则、已有壳网格重划、锐边和穿透检查 |
| Volume Mesh | `volume-mesh` | TETRA RAPID、CAD Map、MapBlock 准备与填充、直线扫掠与接口审计 |
| 完整配置 | `full` | 默认公开全部工具，适合跨领域任务 |

三个专用组共用连接和模型状态、任务查询与取消、打开与保存、实体查找、特征与几何读取、证据分页和质量工具。质量报告、分页、定位和修复只在公共清单定义一次。两个网格组还共用 FACE 网格读取、分段、冻结、自由节点和相交检查。每个工具在同一前端只公布一次。质量检查和修改仍要求各自契约指定的 deck、实体范围和前置条件。

功能注册表提供 `ansa_model_features_status` 或 `ansa_model_features_list` 时，各专用组会公开已注册的查询。Surface Mesh 公开 `ansa_mesh_surface_remesh`。两个网格组均公开 `ansa_mesh_mapped_surface`。

### Deck 支持

下表记录工作源码的调用范围。通用几何与网格写入支持 NASTRAN、LS-DYNA、ABAQUS、ANSYS 和 OPTISTRUCT，具体操作遵循各自的范围与保护条件。真机覆盖以[五种常用 deck 验收](acceptance.md#2026-12-09-五种常用-deck-的几何与网格)为准。传入的 `deck` 必须是当前活动模型的 deck。

| 工具或操作 | 当前范围 |
| --- | --- |
| `ansa_cad_partition`、STEP 导入和导出 | STEP 按几何及文件操作的契约执行。求解器文件输入输出按明确指定的格式执行。 |
| `ansa_geometry_select`、`ansa_geometry_preview` 的普通预览、`ansa_geometry_features`、`ansa_geometry_sweep_candidates`、`ansa_mesh_seed_read` | 使用当前 ANSA deck。模型、单位、实体类型与预算限制见各工具。 |
| `ansa_model_inspect` 的 FACE 属性和 Basic 几何检查 | 使用当前 ANSA deck。Basic 按原生 Check 可用性执行。FACE 和壳单元显隐按当前 deck 的实体类型回读。 |
| `ansa_geometry_preview(include_delete_conditions=true)`、`ansa_geometry_delete`、`ansa_geometry_boundary_prepare`、`ansa_geometry_partition_plan/apply`、`ansa_hole_fill`、`ansa_model_features_recognize` | 五种常用 deck。 |
| `ansa_batchmesh_shell`、`ansa_batchmesh_session_create`、`ansa_batchmesh_session`、`ansa_batchmesh_run`、`ansa_mesh_settings` | 五种常用 deck 共用原生 Session 和参数接口。涉及 FE 卡片与范围保护时按当前 deck 回读。 |
| `ansa_feature_treatment` 的单特征规则 | NASTRAN，按各规则契约执行。 |
| `ansa_mesh_scope_read`、`ansa_mesh_freeze`、`ansa_mesh_seed_apply`、`ansa_mesh_mapped_surface`、`ansa_mesh_delete` | 五种常用 deck。 |
| `ansa_mesh_faces`、`ansa_mesh_surface_remesh(method="remesh_by_length")` | 五种常用 deck，也保留 NX Nastran 的 FACE 条件读取与按长度重铺。 |
| `ansa_mesh_check`、`ansa_check_run`、`ansa_mesh_intersections`、`ansa_mesh_failed_elements` | 按当前 deck 的原生卡片与 Check 可用性执行。 |
| `ansa_mesh_penetrations` | 用户指定厚度使用当前 deck 对应的壳单元。按属性厚度模式限 NASTRAN PSHELL。 |
| `ansa_mesh_volume`、`ansa_mesh_hex_map`、`ansa_mesh_cad_map`、MapBlock 准备、检查、端盖、填充和返工、孔环准备和填充、扫掠和接口审计 | 使用五种常用 deck 的原生卡片，适用各自的几何与质量契约。 |
| `ansa_mesh_block_plan`、`ansa_mesh_seed_plan`、`ansa_mesh_evidence_page` | 规划使用调用方数据。证据分页沿用原报告的模型和 deck 绑定。 |

### 面网格入口迁移

旧 `ansa_mesh_surface` 已退役，包括显式传 `method="length"` 和省略 `method` 的局部初划调用。符合条件的无 FE 整 Part 初划使用 `ansa_batchmesh_shell`。原来按 FACE 指定范围的局部初划没有等价的专用 MCP 入口，迁移时应核对实际划分范围。

旧 `mapped_existing_seeds` 调用改用 `ansa_mesh_mapped_surface`，传明确的 `deck`、`faces` 和 `seed_scope`。已有壳网格使用 `ansa_mesh_surface_remesh` 的 `remesh_existing` 或 `remesh_by_length`。查询历史操作使用原 `task_id` 或 `operation_id`。 [四边映射源面](reference/structured-meshing.md#保留整数-cons-种子的四边映射源面) · [已有壳网格重划](reference/surface-remesh.md)

## 当前入口

| 任务和起始状态 | 优先入口 |
| --- | --- |
| 已识别、无 FE 的整 Part 初次划分壳网格 | [`ansa_batchmesh_shell`](reference/batch-mesh.md#整-part-初始壳网格) |
| 执行已有命名 Session，或需要单独配置特征规则 | [`ansa_batchmesh_run` 和分段 Batch Mesh 工具](reference/batch-mesh.md#单-session-执行) |
| 查找 FACE 或准备删除 | 查找用 `ansa_geometry_select`。准备删除直接用 `ansa_geometry_preview(include_delete_conditions=true)`。 [几何排序、预览与删除](reference/operations.md#几何排序预览与删除) |
| 检查网格质量、锐边或自由节点 | 通用质量用 `ansa_mesh_quality_report`，锐边用 `ansa_mesh_check(check="sharp_edges")`，自由节点用 `ansa_check_run(check="free_nodes")`。 [检查工具](reference/operations.md#检查工具) |
| 已有未网格的封闭盒体，需要 TETRA RAPID | `ansa_mesh_volume`，要求轴对齐且边界为六个一阶四边形。 |
| 六面 CAD 需要准备 MapBlock，或已有待填充 MapBlock | 按单块或块组用 `ansa_mesh_map_block_prepare` 或 `ansa_mesh_map_blocks_prepare`。已有待填充块先用 `ansa_mesh_map_block_inspect` 回读端盖和侧壁，再用 `ansa_mesh_map_block_fill`。 |
| 已有规则边界或壳源面，需要映射或扫掠 | 按 deck 和输入范围选择 CAD Map、Hex Map 或直线扫掠。 [体网格入口选择](reference/structured-meshing.md#体网格入口选择) |

### 工具清单

| 分组 | 工具 |
| --- | --- |
| 连接与面板（3） | `ansa_connection_status`、`ansa_model_snapshot`、`ansa_panel_show` |
| 任务（3） | `ansa_task_query`、`ansa_task_cancel`、`ansa_task_list` |
| 日志（1） | `ansa_log_read` |
| 本机记忆（2） | `ansa_memory_read`、`ansa_memory_write` |
| NASTRAN GRID（4） | `ansa_grid_create`、`ansa_grid_read`、`ansa_grid_update`、`ansa_grid_delete` |
| 通用实体与节点（9） | `ansa_entity_count`、`ansa_entity_list`、`ansa_entity_get`、`ansa_entity_create`、`ansa_entity_update`、`ansa_entity_delete`、`ansa_entity_find`、`ansa_entity_bounds`、`ansa_node_coordinates` |
| 模型（10） | `ansa_model_save`、`ansa_model_summary`、`ansa_model_includes`、`ansa_model_new`、`ansa_model_open`、`ansa_model_inspect`、`ansa_model_export`、`ansa_model_import`、`ansa_model_autosave`、`ansa_model_save_current` |
| 原生 Feature（3） | `ansa_model_features_recognize`、`ansa_model_features_status`、`ansa_model_features_list` |
| Batch Mesh 与特征规则（5） | `ansa_batchmesh_shell`、`ansa_batchmesh_session_create`、`ansa_batchmesh_session`、`ansa_batchmesh_run`、`ansa_feature_treatment` |
| 文件集（1） | `ansa_benchmark_run` |
| 连接（4） | `ansa_connection_list`、`ansa_connection_create`、`ansa_connection_check`、`ansa_connection_apply` |
| 元素类型（1） | `ansa_element_change_type` |
| Part/SET（3） | `ansa_part_create`、`ansa_set_members`、`ansa_set_add` |
| 网格（9） | `ansa_mesh_scope_read`、`ansa_mesh_freeze`、`ansa_mesh_faces`、`ansa_mesh_surface_remesh`、`ansa_mesh_delete`、`ansa_mesh_settings`、`ansa_mesh_volume`、`ansa_mesh_hex_map`、`ansa_mesh_workflow` |
| 结构化网格（24） | `ansa_mesh_interface_audit`、`ansa_mesh_block_plan`、`ansa_mesh_source_audit`、`ansa_geometry_partition_plan`、`ansa_geometry_partition_apply`、`ansa_mesh_sweep`、`ansa_mesh_provenance`、`ansa_mesh_evidence_page`、`ansa_mesh_seed_plan`、`ansa_mesh_sweep_prepare`、`ansa_geometry_features`、`ansa_geometry_boundary_prepare`、`ansa_mesh_seed_read`、`ansa_mesh_seed_apply`、`ansa_mesh_cad_map`、`ansa_geometry_sweep_candidates`、`ansa_mesh_map_block_inspect`、`ansa_mesh_map_block_prepare`、`ansa_mesh_map_blocks_prepare`、`ansa_mesh_map_block_fill`、`ansa_mesh_map_block_caps`、`ansa_mesh_annular_source_prepare`、`ansa_mesh_mapped_surface`、`ansa_mesh_map_block_rework` |
| 机构（4） | `ansa_kinematics_body_create`、`ansa_kinematics_joint_create`、`ansa_kinematics_config_create`、`ansa_kinematics_inspect` |
| 接触（1） | `ansa_contact_inspect` |
| 几何（5） | `ansa_cad_partition`、`ansa_geometry_select`、`ansa_geometry_preview`、`ansa_geometry_delete`、`ansa_hole_fill` |
| 检查（6） | `ansa_check_run`、`ansa_mesh_check`、`ansa_mesh_failed_elements`、`ansa_mesh_intersections`（SHELL 或 CHEXA8/CPENTA6 SOLID）、`ansa_mesh_penetrations`、`ansa_rigid_dependencies` |
| 分析类型网格质量（4） | `ansa_mesh_quality_report`、`ansa_mesh_quality_page`、`ansa_mesh_quality_locate`、`ansa_mesh_quality_repair` |
| 脚本与 API（3） | `ansa_script_validate`、`ansa_script_execute`、`ansa_api_reference` |

`ansa_model_inspect` 的 `action` 合并几何统计、FACE 属性、实体度量、ABAQUS 质量/表面成员、几何/网格检查及显示操作。不同 action 的支持 deck 与参数独立验证。

`ansa_mesh_scope_read`与`ansa_mesh_freeze`提供[关联范围回读及独立冻结/解冻](reference/mesh-scope.md)：区分FE冻结与FACE/Macro及共享CONS锁定，使用新鲜指纹、备份和独立状态回读。

`ansa_mesh_seed_apply`的可选`edit`提供[已有边界重新分段、定长和分布对齐](reference/perimeter-edit.md)，保留旧首次分段模式；已有面网格须先显式处理。

`ansa_mesh_surface_remesh(method="remesh_existing")`提供[已有面网格重划](reference/surface-remesh.md)：完整单FACE Macro范围、显式FREE或mapped及单元类型，保护周界、邻面FE和工程引用，并恢复全局配置。

`ansa_mesh_surface_remesh(method="remesh_by_length")` 在完整的显式 CAD FACE 范围按指定尺寸重铺已有壳网格，回读共享边节点、CAD 与非目标网格。范围及原有工程引用门禁见[按指定尺寸重铺](reference/surface-remesh.md#按指定尺寸重铺)。

`ansa_model_features_recognize` 在显式 Part 上执行 [Shell／Solid 原生特征识别](reference/model-features.md#受控特征识别)。默认只读计划，应用核对计划指纹、写前备份及识别结果。Shell 模式单选 Ribs 2D 时支持显式壳网格输入。

`ansa_model_features_status` 只读查询已有识别状态，`ansa_model_features_list` 可读取原生成员及实际 Part、FACE、CONS 关系，并为关联证据提供模型快照指纹和分页时效复核。见[只读关联与生命周期基础](reference/model-features.md#基础只读关联)。

`ansa_model_features_list(include_contents=true)` 在指定 CAD Feature 含附属壳单元，且原生宏与 Part 归属核对通过时，分别提供 `cad_contents` 和 `attached_fe`。附属壳单元回读只验证成员归属。 [附属壳单元回读](reference/model-features.md#附属壳单元回读) · [限定验收记录](acceptance.md#2026-11-11-feature-附属壳单元与局部网格)

整 Part 初始壳网格使用 [`ansa_batchmesh_shell`](reference/batch-mesh.md#整-part-初始壳网格)。Batch Mesh 另提供命名 Session 创建、特征规则配置、单 Feature Treatment 及受控执行。Round 圆孔支持设置、覆盖和清除实例规则，完整实例参数的读取仍待核实。见 [Batch Mesh 契约](reference/batch-mesh.md)。

`ansa_hole_fill` 在显式 Part 范围内按孔径预览和填充已识别的圆形内孔，支持排除 Feature。见[按直径阈值填小孔](reference/batch-mesh.md#按直径阈值填小孔)。

`ansa_cad_partition` 用于干净单实体 STEP 的对称性预检、试切与导出。`symmetry` 只读核对候选镜面和旋转，`preview` 真试切并回读闭合体块和公共面，`export` 校验预览指纹并重读导出文件。使用独立 CAD Python，参数和交接见[外部 STEP 分块](reference/cad-partition.md)。

## 使用契约

- 模型任务先取得当前 `expected_target` 与 `expected_model`，保留原 `operation_id` 和返回的 `task_id`。
- 删改提交最近回读的预期字段、坐标或范围；需要备份的操作提供新的 `.ansa` 备份路径。
- `queued` 只表示任务已登记，需查询终态。超时和断线不代表取消；不确定时查询原任务并独立回读。
- 参数中的长度、面积、体积和质量遵循模型单位；接口不会替用户转换单位体系。
- 工具已注册不表示所有实体类型、deck、复杂几何或求解行为均已验收。

`ansa_mesh_map_block_caps(action="plan"/"apply")` 编辑一个显式 `volume_id` 的 master/slave FACE 集合，每个 cap 可包含多个 FACE。支持五种常用 deck 已保存的毫米模型。目标须为 Ready to Mesh、Unmeshed、未冻结且无实体单元。其他块可以已填充，独立回读保护全部既有实体、共享面和网格配置。详见[局部准备与端盖](reference/structured-meshing.md#已有实体旁的局部准备与端盖)。

`ansa_mesh_map_block_rework` 分计划与应用撤回明确选定的块组实体，保留边界壳网格和节点以及组外实体，再按原生端盖与填充路径续作。见[限定块组的实体返工](reference/structured-meshing.md#限定块组的实体返工)。

`ansa_mesh_map_block_fill` 保留原有 `volume_id` 单块和 `volume_ids` 矩形块组契约。只有显式传入 `annular_options` 才选择孔环路径；它必须与恰好四个 `volume_ids` 一起使用，不能与 `volume_id` 同用。选项键为 `source_face_ids`（4 个 FACE ID）、`center`（3 个坐标）、`axis`（3 个分量的单位向量）、`inner_radius`、`outer_radius`、`distance` 和 `max_chord_error`，由后端严格校验。

该路径限完整、已保存的 NASTRAN mm 单 Part 局部孔环，且块必须为恰好 4 个 Ready/Unmeshed MapBlock；范围上限为 64 FACE、2000 个边界 SHELL，源端和对应端各最多 400 个 SHELL。计划绑定全局网格设置，并在应用后回读确认；此路径不设置 target length。应用只调用一次原生 `VolumesRemesh`，可生成 CHEXA/CPENTA；保护原边界网格与 CAD，并审计完整外皮、共享 FACE 和正体积实体回读。几何匹配容差及返回语义见[孔环填充契约](reference/structured-meshing.md#已有孔环-mapblock-直接填充)。此有限范围不承诺源层对应、连续 CAD、质量验收或 GUI 验收。

孔环填充参数片段示例（其余公共任务参数仍按工具 schema 提供）：

```json
{
  "action": "plan",
  "deck": 1,
  "volume_ids": [101, 102, 103, 105],
  "annular_options": {
    "source_face_ids": [201, 202, 203, 204],
    "center": [0.0, 0.0, 0.0],
    "axis": [0.0, 0.0, 1.0],
    "inner_radius": 10.0,
    "outer_radius": 20.0,
    "distance": 5.0,
    "max_chord_error": 0.02
  }
}
```

`ansa_geometry_features` 可选 `sweep_options` 诊断显式六面域的源面、目标面及四侧壁对应。拓扑通过仍保持连续 CAD 几何未验证和整体 `incomplete`，不授权实体生成；输入、证据分页和适用范围见[有限六面直扫对应诊断](reference/structured-meshing.md#有限六面直扫对应诊断)。

## 专项参考

| 文档 | 范围 |
| --- | --- |
| [ABAQUS](reference/abaqus.md) | QUAD、HEXA8、网格后续操作、机构、接触与质量 |
| [模型与操作](reference/operations.md) | 模型文件、实体、组织、几何、检查和连接 |
| [网格质量](reference/mesh-quality.md) | 四类原生模板、ANSA 项目准则、报告／定位／受控修复与旧 profile 兼容 |
| [结构化网格](reference/structured-meshing.md) | NASTRAN 显式块规划、CAD 特征读取、整数分段、合批预检、接口审计、受控分割与直线扫掠、来源阶段记录和证据分页 |
| [复杂六面体网格 Skill](../skills/complex-hex-meshing/SKILL.md) | 分块、种子、共形源面和受控合批的工程工作流 |
| [任务、脚本及 API](reference/tasks-api.md) | 状态、幂等、取消、恢复、日志、记忆和脚本 |
| [验证范围](acceptance.md) | 当前环境、既有证据和未验证范围 |

旧 79 项统计迁移功能，当前 105 项统计工作源码注册的接口。历史入口对应见[迁移映射](reference/legacy-mapping.md)和机器可读 [tool-mapping.json](tool-mapping.json)，完整 schema 以服务返回为准。
