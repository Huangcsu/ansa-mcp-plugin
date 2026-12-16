# MCP 工具参考

当前工作源码注册 117 个 MCP 工具。结构化网格、几何特征、受控 CONS 辅助曲线转换、原始 CONS 分段设置、有限六面 CAD Map、孔环源面准备及 MapBlock caps 设置的验收范围见[验收记录](acceptance.md)，尚未完成发行集成。工具的实际输入与输出 schema 由服务返回；下表提供能力入口，具体范围见对应参考。

## 工具组配置

使用启动参数 `--tool-profile` 选择当前 MCP 前端公开的工具。重新连接相应前端后，客户端会看到该配置的工具清单。

MCP 初始化响应的 `instructions` 提供当前工具组的常用入口。客户端未展示这段提示时，可直接按工具描述和输入 schema 选用。切换工具组后重新获取 `tools/list`，不要沿用另一组的调用清单。

| 工具组 | 参数值 | 专用能力 |
| --- | --- | --- |
| Geometry | `geometry` | CAD 导入导出、STEP 试切、FACE 筛选与删除准备、填孔、边界辅助曲线和平面切分 |
| Surface Mesh | `surface-mesh` | 整 Part 壳网格、Batch Mesh Session 与特征规则、已有壳网格重划、锐边和穿透检查 |
| Volume Mesh | `volume-mesh` | STEP 试切和导入、受控六面体任务、TETRA RAPID、CAD Map、MapBlock 准备与填充、直线扫掠与接口审计 |
| 完整配置 | `full` | 默认公开全部工具，适合跨领域任务 |

三个专用组共用连接和模型状态、任务查询与取消、打开与保存、原生视图取证、实体查找、特征与几何读取、证据分页和质量工具。质量报告、分页、定位和修复只在公共清单定义一次。两个网格组还共用 FACE 网格读取、分段、冻结、自由节点和相交检查。每个工具在同一前端只公布一次。质量检查和修改仍要求各自契约指定的 deck、实体范围和前置条件。

功能注册表提供 `ansa_model_features_status` 或 `ansa_model_features_list` 时，各专用组会公开已注册的查询。Surface Mesh 公开 `ansa_mesh_surface_remesh`。两个网格组均公开 `ansa_mesh_mapped_surface`。

### Deck 支持

下表记录工作源码的调用范围。通用几何与网格写入支持 NASTRAN、LS-DYNA、ABAQUS、ANSYS 和 OPTISTRUCT，具体操作遵循各自的范围与保护条件。真机覆盖以[五种常用 deck 验收](acceptance.md#2026-12-09-五种常用-deck-的几何与网格)为准。传入的 `deck` 必须是当前活动模型的 deck。

| 工具或操作 | 当前范围 |
| --- | --- |
| `ansa_cad_partition`、CAD 导入和导出 | 外部分块限 STEP。原生 CAD 格式见[文件契约](reference/operations.md)。求解器文件输入输出按明确指定的格式执行。 |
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
| 需要绑定窗口的全景或局部视图 | `ansa_view_capture`，用 `focus` 对已显示的 FACE、SHELL 或 SOLID 取景并核对包围盒。 [原生视图取证](reference/operations.md#原生视图取证) |
| 已识别、无 FE 的整 Part 初次划分壳网格 | [`ansa_batchmesh_shell`](reference/batch-mesh.md#整-part-初始壳网格) |
| 已有一阶壳网格，按目标尺寸重划或保留周界重划 | 先用 `ansa_mesh_faces` 核对 Macro 和 SHELL，再按[重划条件](reference/surface-remesh.md)选 `ansa_mesh_surface_remesh` 的 `remesh_by_length` 或 `remesh_existing`。 |
| 未划单 FACE Macro 需要结构化四边形源面 | `ansa_mesh_faces` 回读面条件，`ansa_mesh_seed_read` 读取原生分段。要改已有周界时按[周界编辑](reference/perimeter-edit.md)取得两份指纹。改后重新读取，再用 `ansa_mesh_mapped_surface`。 |
| 执行已有命名 Session，或需要单独配置特征规则 | [`ansa_batchmesh_run` 和分段 Batch Mesh 工具](reference/batch-mesh.md#单-session-执行) |
| 查找 FACE 或准备删除 | 查找用 `ansa_geometry_select`。准备删除直接用 `ansa_geometry_preview(include_delete_conditions=true)`。 [几何排序、预览与删除](reference/operations.md#几何排序预览与删除) |
| 检查网格质量、锐边或自由节点 | 通用质量用 `ansa_mesh_quality_report`，锐边用 `ansa_mesh_check(check="sharp_edges")`，自由节点用 `ansa_check_run(check="free_nodes")`。 [检查工具](reference/operations.md#检查工具) |
| 已有未网格的封闭盒体，需要 TETRA RAPID | `ansa_mesh_volume`，要求轴对齐且边界为六个一阶四边形。 |
| 分块导入后有成对的接口面 | 用 `ansa_mesh_interface_faces` 检查相同 CONS 集合和已有壳。传 face_blocks 和 target_length 协调分段及端面，确定唯一铺网侧。 |
| 多块填充后检查共节点 | 用 `ansa_mesh_interface_audit(volume_ids=…)` 从公共 FACE 壳连接校验接口并定位异常块。 |
| 已确认共边的重合面 | `ansa_geometry_remove_double` 逐对去重，重读 FACE 与 CONS。 |
| 实心圆面 O-grid | `ansa_mesh_circular` 显式指定四条弧各自相同的整数分段。 |
| 已铺面网格的闭合体域 | `ansa_mesh_regions` 核对各块与外皮，共用 FACE 写入相邻两组，确认后检测 VOLUME。 |
| NASTRAN 缺少实体属性 | 用 `ansa_mesh_solid_property` 从已有 MAT1 计划并创建 PSOLID。 |
| 两端均由多片矩形组成的单一直扫域 | 用 `ansa_mesh_map_block_compound` 核对平移配对并准备，检查端盖后用 `ansa_mesh_map_block_fill(volume_id=…)`。 |
| 六面 CAD 需要准备 MapBlock，或已有待填充 MapBlock | 按单块或块组用 `ansa_mesh_map_block_prepare` 或 `ansa_mesh_map_blocks_prepare`。已有待填充块先用 `ansa_mesh_map_block_inspect` 回读端盖和侧壁，再用 `ansa_mesh_map_block_fill`。 |
| 已有规则边界或壳源面，需要映射或扫掠 | 按 deck 和输入范围选择 CAD Map、Hex Map 或直线扫掠。 [体网格入口选择](reference/structured-meshing.md#体网格入口选择) |

### 工具清单

| 分组 | 工具 |
| --- | --- |
| 连接与面板（6） | `ansa_instance_launch`、`ansa_target_select`、`ansa_instance_exit`、 `ansa_connection_status`、`ansa_model_snapshot`、`ansa_panel_show` |
| 六面体受控任务（1） | [`ansa_hex_workflow`](reference/hex-workflow.md) |
| 任务（4） | `ansa_read_batch`、`ansa_task_query`、`ansa_task_cancel`、`ansa_task_list` |
| 日志（1） | `ansa_log_read` |
| 本机记忆（2） | `ansa_memory_read`、`ansa_memory_write` |
| NASTRAN GRID（4） | `ansa_grid_create`、`ansa_grid_read`、`ansa_grid_update`、`ansa_grid_delete` |
| 通用实体与节点（9） | `ansa_entity_count`、`ansa_entity_list`、`ansa_entity_get`、`ansa_entity_create`、`ansa_entity_update`、`ansa_entity_delete`、`ansa_entity_find`、`ansa_entity_bounds`、`ansa_node_coordinates` |
| 模型（10） | `ansa_model_save`、`ansa_model_summary`、`ansa_model_includes`、`ansa_model_new`、`ansa_model_open`、`ansa_model_inspect`、`ansa_model_export`、`ansa_model_import`、`ansa_model_autosave`、`ansa_model_save_current` |
| 视图（1） | `ansa_view_capture` |
| 原生 Feature（3） | `ansa_model_features_recognize`、`ansa_model_features_status`、`ansa_model_features_list` |
| Batch Mesh 与特征规则（5） | `ansa_batchmesh_shell`、`ansa_batchmesh_session_create`、`ansa_batchmesh_session`、`ansa_batchmesh_run`、`ansa_feature_treatment` |
| 文件集（1） | `ansa_benchmark_run` |
| 连接（4） | `ansa_connection_list`、`ansa_connection_create`、`ansa_connection_check`、`ansa_connection_apply` |
| 元素类型（1） | `ansa_element_change_type` |
| Part/SET（3） | `ansa_part_create`、`ansa_set_members`、`ansa_set_add` |
| 网格（9） | `ansa_mesh_scope_read`、`ansa_mesh_freeze`、`ansa_mesh_faces`、`ansa_mesh_surface_remesh`、`ansa_mesh_delete`、`ansa_mesh_settings`、`ansa_mesh_volume`、`ansa_mesh_hex_map`、`ansa_mesh_workflow` |
| 结构化网格（30） | `ansa_geometry_remove_double`、`ansa_mesh_circular`、`ansa_mesh_regions`、 `ansa_mesh_interface_audit`、`ansa_mesh_block_plan`、`ansa_mesh_source_audit`、`ansa_geometry_partition_plan`、`ansa_geometry_partition_apply`、`ansa_mesh_sweep`、`ansa_mesh_provenance`、`ansa_mesh_evidence_page`、`ansa_mesh_seed_plan`、`ansa_mesh_sweep_prepare`、`ansa_geometry_features`、`ansa_geometry_boundary_prepare`、`ansa_mesh_seed_read`、`ansa_mesh_seed_apply`、`ansa_mesh_cad_map`、`ansa_geometry_sweep_candidates`、`ansa_mesh_map_block_inspect`、`ansa_mesh_interface_faces`、`ansa_mesh_solid_property`、`ansa_mesh_map_block_compound`、`ansa_mesh_map_block_prepare`、`ansa_mesh_map_blocks_prepare`、`ansa_mesh_map_block_fill`、`ansa_mesh_map_block_caps`、`ansa_mesh_annular_source_prepare`、`ansa_mesh_mapped_surface`、`ansa_mesh_map_block_rework` |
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

### 原生视图入口

`ansa_view_capture` 通过绑定窗口取得 `current`（当前）、`front`（正视）、`left`（左视）、`top`（俯视）或 `isometric`（等轴测）原生画布。MCP `image/png` content 携带像素，JSON 回执记录尺寸和指纹。单张 PNG 最大 384 KiB，超出预算时按原画布比例缩小。接口和任务查询见[原生视图取证](reference/operations.md#原生视图取证)。

## 合并独立只读查询

四个工具组均可使用 `ansa_read_batch`。沿用同一份 `expected_target`、`expected_model` 和快照中的 `deck`，可选 `ttl_seconds` 对每项分别生效。以下为 `reads` 字段的示例值。

```json
[
  {"operation_id":"summary-1","tool":"model_summary"},
  {"operation_id":"parts-1","tool":"entity_find","pattern":"Bracket"},
  {"operation_id":"faces-2","tool":"entity_list","entity_type":"FACE","limit":20}
]
```

每批 1 至 8 项，另支持 `entity_get`，需提供已知的 `entity_type` 和 `entity_id`。查询依赖上一步返回的 ID 时分批执行。子项参数与同名单项工具一致，共享参数只在顶层传入。每项使用独立的 `operation_id`，原任务的幂等规则继续生效。

前端先验证整批参数结构，再逐项提交给原任务队列。每项分别校验目标和模型，不能保证读取期间模型完全不变。所有提交结束后共用短读等待时间（默认 3 秒），该时间不含提交耗时。普通查询仍可单独调用。

- 查看 `data.items` 中每项的 `status`、`task_id` 和 `data.result`。全部成功为 `succeeded`，有待定项且无错误为 `pending`，存在失败、未知或未提交项为 `partial`，顶层 `error.code` 为 `BATCH_PARTIAL`。即使顶层报错，也要保留已受理项的回执。
- 提交被拒或当时已知结果不确定时，停止继续提交，后续项标为 `not_submitted`。执行失败不会撤回其他任务。整批没有独立任务 ID。
- 内联数据共享 256 KiB 预算。出现 `result_omitted`、未完成或结果未知时，使用 `ansa_task_query` 查询该项原任务，不能换键重放整批。

## 续用模型上下文和实体范围

同一只读阶段可沿用快照的 `target` 和 `model.epoch`。中断后先确认活动窗口，再调用 `ansa_model_snapshot`，在 `expected_target` 之外传入例如 `"reuse_operation_ids": ["parts-1", "faces-2", "summary-1"]`。省略该参数沿用原快照行为。一次可提供 1 至 8 个互不重复的原操作 ID。

后端取得一次当前快照，按输入顺序在 `data.reuse` 逐项返回历史线索，不重新执行原任务。

| 成功的来源任务 | 可复用内容 |
| --- | --- |
| `ansa_model_summary` | `summary` 中的统计和缺项，未知值仍为 null |
| `ansa_entity_list`、`ansa_entity_find` | 仅原页，保留 offset、limit、total，按原生类型分组，重名结果仍需筛选 |
| `ansa_mesh_scope_read` | 仅显式选择，不包含扩展邻域、冻结目标或旧指纹 |

实体组 `scopes` 使用 `deck`、`entity_type`、`entity_ids`，可用于匹配类型及数量限制的只读查询。每项带 `hint_only=true` 或失败原因 `reason`。来源不可用、窗口或模型上下文变化、模型更替检测不足、证据缺失都会阻止复用。同一实例会话内有后续写任务时返回 `write_since_read`，包括排队、失败或结果未知的写任务。先核实原任务，再重新读取受影响范围。

任务历史无法识别所有手工或外部原位修改。此时重新查实体。写入前仍须按工具契约重新核对实体、范围指纹和备份。

## 根据任务回执恢复

通用任务回执保留原有 `status`、`error.code`、`error.message` 和任务编号。待定或失败时检查可选的 `recovery`，批量读取逐项查看 `data.items[].recovery`。其中 `action` 标识处理方式，`message` 说明核对要点，`replay_allowed` 固定为 `false`。有足够信息时，`next_call` 提供只读工具名和参数。前端不会自动调用它。

| action | 下一步 |
| --- | --- |
| `wait_original` | 用原编号查询，建议单次等待 3000 ms。仍在运行时遵守任务整体等待预算 |
| `reconcile_original` | 用原编号和 `wait_ms=0` 核对一次。提交回执丢失时使用原 operation_id |
| `stop_and_verify` | 核对后仍未知，停止轮询和后续提交，检查执行记录并独立回读 |
| `verify_identifiers`、`inspect_conflict` | 检查运行目录、编号配对和原请求。查不到记录不能证明未执行 |
| `check_connection`、`verify_target` | 检查连接与活动窗口，多窗口目标不明确时由用户选择 |
| `refresh_model`、`resolve_entities` | 重新取得模型快照或定位实体，废弃过期的 ID、范围和指纹 |
| `check_arguments`、`check_preconditions` | 对照当前 schema、原始错误和写入门禁检查请求 |
| `verify_effects` | 写入失败或操作类型不明，先核对原任务、备份和实际模型变化 |
| `review_terminal`、`inspect_failure` | 结合派发、执行记录和范围回读决定后续步骤 |

例如，提交响应丢失且仅知道操作编号时，恢复建议中的 `next_call` 形如

```json
{"tool":"ansa_task_query","arguments":{"operation_id":"mesh-42","wait_ms":0}}
```

参数在进入工具前被 MCP SDK 拒绝时，按 SDK 的字段错误检查请求。没有恢复建议时仍遵守原任务保护规则，不能据此推断可重试。

## 使用契约

- 模型任务先取得当前 `expected_target` 与 `expected_model`，保留原 `operation_id` 和返回的 `task_id`。
- 删改提交最近回读的预期字段、坐标或范围；需要备份的操作提供新的 `.ansa` 备份路径。
- `queued` 只表示任务已登记，需查询终态。超时和断线不代表取消；不确定时查询原任务并独立回读。
- 参数中的长度、面积、体积和质量遵循模型单位；接口不会替用户转换单位体系。
- 工具已注册不表示所有实体类型、deck、复杂几何或求解行为均已验收。
- 网格流程只使用绑定窗口的 MCP 原生视图证据。Computer Use 和 GUI 自动化不参与视角切换、原生弹窗确认或失败降级；缺少 FE 依赖的 `image/png` 时对应结论为 `incomplete`。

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

旧 79 项统计迁移功能，当前 117 项统计工作源码注册的接口。历史入口对应见[迁移映射](reference/legacy-mapping.md)和机器可读 [tool-mapping.json](tool-mapping.json)，完整 schema 以服务返回为准。
