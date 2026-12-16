# 通用操作工具契约

本文概括模型、实体、几何、检查和连接工具的共同契约。ABAQUS 网格与接触见[ABAQUS 工具契约](abaqus.md)，任务持久状态、脚本和 API 查询见[任务与 API](tasks-api.md)。每项工具的限定验收范围见[工具映射](../tools.md)和[验收索引](../acceptance.md)。

## 共同前提

- 模型任务先取得当前 `expected_target` 和 `expected_model`；目标或模型代次过期时写入会失败。
- 模型写入使用唯一 `operation_id`，并在执行前核对目标、模型代次、实体身份及显式前置字段。
- 任务型工具结果位于 `data.result`；连接状态及同步快照等入口直接返回 `data`。任务成功表示接口执行完成，问题计数和业务结论仍须读取结果字段。
- 模型写入遵循单活动目标、单模型和所属 ANSA 主线程；工具不自动修复、重放或清理失败后的部分效果。

## 工程方案中的对称性检查

几何对称性由 Agent 结合当前模型只读核对。代表域选择与复制验收见[复杂六面体网格 Skill](../../skills/complex-hex-meshing/SKILL.md#确定处理范围)。各工具按其 schema 执行目标绑定、备份、范围检查和回读。

## 模型生命周期与文件

| 工具 | 关键参数 | 回包与限制 |
| --- | --- | --- |
| `ansa_model_new` | `preservation="backup"`（默认）或 `"discard"`；备份模式要求 `backup_path` | 创建新模型；返回动作、路径、原生返回码和备份记录 |
| `ansa_model_open` | 绝对 `path`、备份模式和 `backup_path` | 只打开存在的绝对 `.ansa`；拒绝路径穿越和重解析点；返回 `model_after` 所需上下文 |
| `ansa_model_save` | 绝对 `path`、`overwrite` | 另存副本；返回保存成功和路径 |
| `ansa_model_save_current` | `expected_path`、严格 `overwrite=true` | 当前 `DataBaseName()` 必须与路径一致；返回文件大小、SHA-256 和实际当前路径 |
| `ansa_model_autosave` | 已存在的绝对 `directory` | 生成唯一 `.ansa` 副本，保持当前数据库路径，返回文件指纹 |
| `ansa_model_export` | `format`、绝对 `path`、`overwrite`、`scope` | NASTRAN、ABAQUS、LSDYNA 仅限 `all`。STEP、IGES、CGR 仅限 `visible`。ACIS、JT 支持 `all` 或 `visible`。JT 请求几何与离散数据。核对输出文件指纹 |
| `ansa_model_import` | `format`、绝对 `path`、`mode`、`preservation`、`backup_path` | 求解器文件只支持 `merge` 并固定 ID 偏移。CAD 必须显式 `replace`，默认备份，可指定 `expected_source_sha256`。仅确认空模型且允许丢弃时使用 `require_empty=true` 和 `preservation="discard"` |

CAD 导入调用 `base.Open`，核对源文件、模型路径、面数、面积和 `model_after`。支持 STEP（.step/.stp）、IGES（.igs/.iges）、ACIS（.sat）、JT（.jt）。另有仅导入的 PARASOLID（.x_t/.x_b）、CATIA（.catpart/.catproduct）、NX（.prt）、SOLIDWORKS（.sldprt/.sldasm）入口，受本机转换器、许可和装配依赖限制。CGR（.cgr）仅导出。文件生成和几何回读均不能证明无损转换。

受控 STEP 导入使用 `require_empty=true` 时，若模型内仍有默认实体，须提供匹配的 `expected_source_sha256`，且这些实体必须是本次备份并执行 `ansa_model_new` 后记录的原生工作平面和空 Part。模型、授权、实体身份和卡片值均须保持一致，另行检查几何拓扑为空。不能仅凭面数为零丢弃模型。

路径必须是绝对路径，父目录须存在，已有目标必须显式覆盖。备份不能覆盖源文件或当前模型。导入失败可能有模型副作用；先查询原任务并重新读取模型。

供外部 CAD 试切使用的源 STEP 按三态处理：

1. 有可与当前目标核对的同版 STEP 时复用，记录绝对路径与 SHA-256。
2. 没有同版 STEP 但绑定窗口可交互时，显示并回读完整可见 CAD，再调用 `ansa_model_export(format="STEP", scope="visible")`。原生弹窗由用户在绑定窗口确认，这条现有交互路径不由 `ansa_view_capture` 自动化。任务排队、超时或结果未知时，沿原 `operation_id` / `task_id` 查询。`SaveFileAsStep` 返回 0 只表示调用结束，成功还要求存在有效 ISO-10303-21 文件、文件指纹与任务回执一致。
3. 无人值守且没有可核对的源 STEP 时，说明阻塞及所需输入，不用截图、估算或未核验文件替代源几何。

`ansa_hex_workflow` 是复杂六面体任务的受控入口，开放于 `full` 和 `volume-mesh`。`begin` 对当前绑定会话启用保护，`propose` 提交 `switch`、`partition`、`mesh` 或 `finish` 阶段，`status` 查询确认状态及 `review_id`。确认来自已绑定 ANSA 插件面板的「确认当前阶段」。工具请求只提交提议。

- 已有效绑定的同一进程、会话和授权再次点击「连接此窗口」时刷新状态，保留绑定代次。窗口切换、授权丢失或进程重启仍须重新核对。重复连接不能批准方案。
- `status` 返回 `pending` 时，`review_delivered=true` 表示当前桥接端已回执接收该 `review_id`，不证明按钮可见或已经批准。为 false 时先核对连接和原提议的送达状态，避免重复提交。原绑定或模型变化后按 `stale` 原因核对并重新提议。
- `switch` 附图时使用模板原始 PNG，核对修订号、YAML 文件、CAD 计划和分块 STEP 指纹。有源 STEP 指纹时也须匹配。缺失元数据或错版须重新出图。
- `status` 在目标或模型代次失配时返回 `stale` 和 `requires_new_review=true`。已批准的换模按成功回执依次进入 `awaiting_import`、`awaiting_mesh_review`。
- 直扫的 `mesh` 提议使用完整主 Macro 的 `face_ids`、一组预检的 `shell_ids`、`freeze_source` 及预检、分组分页、FACE 范围和必要的 Macro 分页操作 ID。预估 CPENTA 时须显式允许。批准提交一次后状态为 `consumed`，按任务 ID 查询执行结果，下一组重新取证。

保护范围内的模型替换、切分和网格写入按当前批准的阶段与实体范围提交，通用脚本写入被拒绝。系统保留会话保护；后端重启、换绑定或模型代次与既有批准不匹配时，需按当前阶段重新核对。备份恢复和最终重开前，先处理待查写入并完成面板的 `finish` 确认。[受控同窗导入](../../skills/ansa-view-and-partition/SKILL.md#3-在同一窗口导入试切-step) · [首验写入检查](../../skills/complex-hex-meshing/references/block-group-handoff.md#首验写入检查)

## 窗口选择与退出

1. 查询 `ansa_connection_status`。候选仅覆盖已注册实例。需要新开时调用 `ansa_instance_launch(action="launch", operation_id="open_01")`。启动编号限 1–80 位英文字母、数字、下划线或短横线。同编号只启动一次。用同编号和 `action="status"` 查询，等到 `ready` 后按 `launch_id` 匹配。许可失败、等待注册或结果未知时检查原启动记录，不换号重试。
2. 已有明确目标时核对并沿用。目标不明确时列出模型路径、PID、deck 和绑定状态供用户选择。用最新 `selection_token` 和所选 `instance_id` 调用 `ansa_target_select`，仅选 `selectable=true` 的实例。令牌失效时重新列出。原授权待恢复且原进程仍在时从原窗口面板恢复，未决任务先按原编号核查。
3. 从最新 `active_target` 取 `backend_id`、`instance_id`、`session_id`、`generation`，调用 `ansa_model_snapshot`。核对目标、模型代次和 deck 后才打开 .ansa 或导入 CAD。启动本身不加载用户文件。
4. 仅在需要关闭本次 MCP 启动的专用窗口时，用独立操作编号、`expected_target`、`expected_model`、原 `launch_id` 和全新绝对 .ansa 备份路径 `backup_path` 调用 `ansa_instance_exit`。任务成功只表示已安排退出。主线程在回执确认和未决任务检查后保存并核对备份，再调用 `session.Quit(0)`。用**启动编号**查启动状态，核对 `exited` 和 `exit.backup` 指纹。未确认时保留现场，禁止模拟关闭、强杀或自动丢弃。

## 模型信息

`ansa_model_snapshot` 返回目标、模型代次、版本、deck、路径和写入保护状态。`ansa_panel_show` 返回 `queued` 只表示请求已受理，可见性需另行检查。`ansa_model_summary` 读取当前模型的原生总数、八类计数、deck 名称和节点类型。

| 工具 | 回包重点 |
| --- | --- |
| `ansa_model_summary` | `deck`、`deck_name`、`database`、`entity_count`、`node_type`、`entity_counts`、`count_types`、`counts_complete`、`count_errors` |
| `ansa_model_includes` | 按 ID 升序的 INCLUDE 分页；`total`、`offset`、`limit`、`includes` |
| `ansa_model_inspect(action="geometry_inventory")` | 当前 deck 的可用实体类型计数；`counts`、`has_more` |
| `ansa_model_inspect(action="face_properties")` | 1–100 个 FACE 的面积、中心及可选方向/单位方向/包围盒；逐字段错误和完整性 |
| `ansa_model_inspect(action="entity_metrics")` | 单个显式实体的面积、体积或质量；NASTRAN/OPTISTRUCT 质量为三方向分量，ABAQUS 质量为标量 |

`entity_count` 是原生全实体集合大小，包含内部对象，不能当作分类计数之和或“模型已加载”标志。分类不可读取时计数为 `null` 且 `counts_complete=false`；不得把未知数量解释为零。

FACE 方向来自 `GetFaceOrientation`，不是曲面局部法向；长度和面积/体积沿用当前模型单位。质量查询可能忽略不支持或未网格实体，零值不能单独证明计算完整。

## 原生视图取证

网格流程通过绑定窗口内的 MCP 原生入口取得画布证据。Computer Use、桌面截图和 GUI 自动化不参与标准视角切换、原生弹窗确认、失败处理或任务恢复。

`ansa_view_capture` 的正式契约为：

| 参数 | 契约 |
| --- | --- |
| `operation_id` | 本次视图任务的唯一幂等键；每个阶段或视角使用新键 |
| `expected_target` | 最近读取的绑定实例与会话上下文 |
| `expected_model` | 最近读取的模型代次 |
| `view` | `current`（当前，默认）、`front`（正视）、`left`（左视）、`top`（俯视）或 `isometric`（等轴测） |
| `focus` | 可选局部取景对象，包含当前 `deck`、`entity_type`（FACE、SHELL 或 SOLID）及 1–200 个不重复的正整数 `entity_ids` |
| `ttl_seconds` | 可选任务领取时限，默认 300 秒，范围 0–86400 |

当前实现范围为 ANSA 2026.1.0 GUI 的单一绑定图形窗口和单一模型。工具在所属 ANSA 主线程取得原生画布。省略 `focus` 时，`current` 保持当前相机和显隐，标准预设通过原生 Zoom All 取景。

局部取景示例（仅列出视角与范围参数，编号须来自当前模型）

```json
{"view":"isometric","focus":{"deck":1,"entity_type":"FACE","entity_ids":[1]}}
```

提供 `focus` 时，按当前或预设方向用原生 `ZoomInEnt` 取景。执行前核对 deck、原生类型、ID 和显示状态，目标隐藏时拒绝取景。工具不切换显隐或网格显示模式。标准视角或局部取景在拍摄后恢复并核验相机，失败时也尝试恢复。恢复失败时先核对当前视图。

局部成功回执包含 `scope="entity_focus"`、`camera_restored=true` 和 `focus`。其中 `native_type` 为 deck 对应类型，`bounds.min/max` 为目标联合包围盒，`visible_before_and_after` 仅核对指定实体的原生显隐。相邻实体仍可能遮挡目标，原生缩放也可能裁切边界。检查图片是否覆盖待判区域，必要时换视角或补全景。网格质量与连接仍要独立回读。

成功任务只在 MCP `content` 中增加 `image/png`，JSON 元数据提供视图、目标、模型、宽高、PNG 字节数、SHA-256 及预设恢复状态。回包没有 ANSA 图像文件路径，调用方应直接处理或展示 MCP 像素。回执为 `queued`、尚无终态或传输结果未知时，沿原任务调用 `ansa_task_query`；该查询成功时同样返回原 PNG。任务失败或结果未知时不附带图片，不能用单独元数据、哈希或任务状态替代像素。

单张 PNG 上限为 393216 字节（384 KiB），最长边上限为 4096 像素。先捕获原生画布比例，超预算时按相同比例缩小，最长边分别限制在 1280 和 960 像素。仍超预算时任务失败。1 MiB 桥接帧中留出的空间用于 base64 扩展和任务封装。

`ansa_model_inspect(action="visibility_snapshot")` 与 `ansa_model_inspect(action="entity_visibility")` 仍是 FACE/SHELL 显隐的入口。显隐写入使用刚回读的 `expected_visible`，随后再请求对应视图。

需要剖面时，把经核验的同版 STEP 交给外部 CAD，记录 STEP SHA-256、剖切原点和法向。外部 CAD 剖面只证明 CAD 几何；已划 FE 的网格流、单元形状或接口判断缺少绑定窗口画布像素时，相关证据和结论保持 `incomplete`。

旧部署没有 `ansa_view_capture` 时，仅可通过 [capture_current_view.py](../../skills/ansa-view-and-partition/scripts/capture_current_view.py) 配合 `ansa_script_execute` 取得当前画布。该兼容路径返回 ANSA 机器上的 PNG 文件路径，不切换标准视图、不确认弹窗，也不授权任何 GUI 自动化；当前视角不足以完成判断时说明阻塞。

## 通用实体

| 工具 | 参数 | 回包 |
| --- | --- | --- |
| `ansa_entity_count` | `entity_type`、可选 `deck` | `entity_type`、`count` |
| `ansa_entity_list` | `entity_type`、可选 `fields`、`offset`、1–200 `limit` | `total`、`entities`（引用与字段） |
| `ansa_entity_get` | `entity_type`、正整数 `entity_id`、可选 `fields` | `entity` 与已核实字段 |
| `ansa_entity_find` | `pattern`、`match`、分页 | `total`、`entities` |
| `ansa_entity_bounds` | `entity_type`、1–200 个唯一 ID | `bounds.min/max` |
| `ansa_node_coordinates` | 1–200 个 NASTRAN GRID ID | `nodes` 与 `missing` |

`ansa_entity_create` 接受当前 deck 的 `fields`；首次创建非空字段时必须有可信字段定义。`ansa_entity_update` 同时要求 `expected_fields` 和 `fields`，只在全部旧值匹配后更新。`ansa_entity_delete` 接受 1–200 个 `{entity_id, expected_fields}`，整批预检后使用 `force=false/compress=false` 删除。

通用删除明确拒绝 FACE；FACE 删除必须使用几何删除入口。查询、字段名称和实体类型均以当前 deck 的原生卡片为准。真机验收只覆盖已列明的实体类型，其他类型需要单独核对。

## Part 与 SET

- `ansa_part_create`：创建 ANSAPART，`name` 必填，`module_id` 可选；回读实体身份、`Name` 和 `Module Id`。
- `ansa_set_members`：读取一个 SET 的直接成员，返回 `{deck,type,id}`；嵌套 SET 只作为成员保留，不展开。
- `ansa_set_add`：要求 SET 的非空 `expected_fields`、完整 `expected_members` 和 1–200 个待加入普通成员；拒绝重复、自包含和新增嵌套 SET，加入后核对成员恰为旧集合与新增集合的并集。

SET 直接成员最多 200 项。分页读取不能替代写入所需的完整成员条件。

## GRID 与补充网格

| 工具 | 契约 |
| --- | --- |
| `ansa_grid_create`、`ansa_grid_read`、`ansa_grid_update`、`ansa_grid_delete` | 仅 NASTRAN GRID；创建/读取/更新/删除使用显式坐标，更新和删除要求当前 `expected_position`；回读实体身份和坐标 |
| `ansa_mesh_settings` | `action="read"` 或 `"update"`；更新必须同时给完整 `expected_settings` 和显式变更项；只影响当前 ANSA 会话，不写默认配置 |
| `ansa_mesh_delete` | 1–200 个显式 SHELL 条件；仅删除这些 SHELL，不清理节点或几何 |
| `ansa_mesh_mapped_surface` | 已保存的毫米 CAD，支持 NASTRAN、LS-DYNA、ABAQUS、ANSYS 和 OPTISTRUCT。每个源面为单 FACE 未网格宏、四条简单闭环 CONS，相对边整数分段已配对。保留种子，最多 200 个四节点四边形，新备份/完整格点/归属/全范围保护；[完整契约](structured-meshing.md#保留整数-cons-种子的四边映射源面) |
| `ansa_mesh_surface_remesh` | 对已有一阶壳网格的完整 FACE Macro 保留周界重划或按长度重铺，按模式核对范围并验证新备份。[重划契约](surface-remesh.md) |
| `ansa_mesh_volume` | 已有未网格 VOLUME，边界为六个一阶四边形的轴对齐封闭盒体。验证既有实体属性、材料的正密度及新备份，执行一次 TETRA RAPID 并回读完整 FE、拓扑和体积。 |

`ansa_mesh_volume` 的原生结果可能包含 PYRAMID 和内部节点，不能按纯四面体或固定单元数量解释。`ansa_grid_*` 和上述网格入口的当前验收范围以其工具映射记录为准。

准备 MapBlock、映射六面体或扫掠前，先核对 deck 和起始几何或网格条件。 [体网格入口选择](structured-meshing.md#体网格入口选择)

## 几何排序、预览与删除

`ansa_geometry_select` 和 `ansa_geometry_preview` 支持 `largest_area`、`smallest_area`、`highest_z`、`lowest_z`、`nearest_center`、`normal_pos_z`、`normal_neg_z`。显式 `face_ids` 最多 10000 个；省略时扫描全模型，超过上限拒绝。`limit` 为 1–200；`nearest_center` 必须给 `point`，该点是面中心距离，不是面表面距离。

按面积、位置或法向查找候选 FACE 时用 `ansa_geometry_select`。准备删除时，直接用 `ansa_geometry_preview(include_delete_conditions=true)` 取得同一次排序的候选 FACE、面积、中心、分数、可选单位法向、拟删除 ID、总面积、包围盒和删除条件。此时 `limit` 最多 100。两种读取都保持模型、选择和显示状态。确认范围后，另行调用 `ansa_geometry_delete` 提交最新条件。

`ansa_geometry_delete` 接受 1–100 个由预览取得的完整条件。每个 FACE 必须是独立、未冻结、未网格且边界 CONS 不邻接其他 FACE 的单面宏。支持 NASTRAN、LS-DYNA、ABAQUS、ANSYS 和 OPTISTRUCT。删除使用 `force=false/compress=false`，回读目标、范围外 FACE/CONS 及受保护原生实体和卡片。

回包包括 `requested_face_ids`、删除前后 FACE 数、残留/新增/范围外变化、CONS 变化、`scope_verified` 和 `possible_effects`。失败后可能存在部分删除；先查询原任务并回读，不能改键重放。

## 检查工具

通用质量检查用 `ansa_mesh_quality_report`，通过 `profile` 指定准则，并传 `entity_ids` 或 `scope="all"`／`scope="visible"` 选择范围。无法读取的质量指标记为 `unknown`。 [质量报告契约](mesh-quality.md)

锐边检查使用 `ansa_mesh_check(check="sharp_edges")`，自由节点检查使用 `ansa_check_run(check="free_nodes")`。当前会话准则下的壳单元失败统计使用 `ansa_mesh_failed_elements`。这些网格检查使用 NASTRAN、LS-DYNA、ABAQUS、ANSYS 或 OPTISTRUCT 的原生节点和单元。

| 工具 | 显式范围 | 回包与语义 |
| --- | --- | --- |
| `ansa_check_run` | 1–200 个 GRID 或 NODE，`consider_nodes_with_mass_free` 为严格布尔值 | FreeNodes 静默检查，返回问题统计、失败 ID、连接上下文和报告树 |
| `ansa_mesh_check` | 1–200 个一阶四边形或三角形壳单元，`angle` 满足 `0 < angle < 180`，默认 120 | 固定 `sharp_edges_type=0/exclude_edges=0`，返回叶问题统计及失败单元 ID |
| `ansa_mesh_failed_elements` | 1–200 个一阶四边形或三角形壳单元 | 返回当前会话 MeshQuality 准则和 SHA-256、问题统计和去重失败 ID |
| `ansa_mesh_intersections` | 两组各 1–200 个唯一单元，组间不重叠，`entity_type=SHELL/SOLID` 默认 SHELL | 支持一阶四边形、三角形、六面体和五面体。只检查组间，原生计数、列表项数与去重实体分别返回。 |
| `ansa_mesh_penetrations` | 两组各 1–200 个唯一壳单元，`factor` 为正有限数 | 两组壳属性集合不得相交。`user` 支持三个 deck，`property` 限 NASTRAN PSHELL。 |
| `ansa_rigid_dependencies` | 1–200 个 NASTRAN RBE2 | 核实 GN、GM、CM 和 GRID 连接闭包；返回问题叶、去重 RBE2/GRID 和报告树 |
| `ansa_model_inspect(action="geometry_check")` | 1–100 个活动 deck 的 FACE，原生 Basic 须可用。`single_cons` 为严格布尔值。 | 核验 CONS 归属，返回报告树、问题叶、`failed_cons_ids` 和 `affected_face_ids`。 |
| `ansa_model_inspect(action="mesh_quality")` | 显式 FACE/SHELL/PSHELL 选择 | 只返回原生质量报告；不自动修复 |

表中检查均要求显式范围，保持模型和显示状态。检查成功表示操作已执行，调用方须读取 `issue_counts`、`failed_entity_ids` 和 `reports` 判断问题。零问题只适用于本次已检查的范围。

## 显示与文件集基准

- `ansa_model_inspect(action="visibility_snapshot")` 读取 FACE/SHELL 的类型和 `visible_ids`；监控范围最多 10000 个实体。
- `ansa_model_inspect(action="entity_visibility")` 的显式 `show_only/show_also/hide` 需要 1–200 个实体 ID 和刚从快照取得的 `expected_visible`；`near` 需要正半径，`neighb` 需要 1–20 步。Near/Neighb 是显示写入，可能联动其他类型。
- `ansa_benchmark_run` 对当前 NASTRAN 的 `.ansa/.step/.stp` 文件集做有界顺序统计，默认最多 10 个文件，输出分类计数和排名；成功后打开备份，Open 失败或身份未知时停止后续，不自动恢复。该工具不是工程性能或求解基准。

## 连接对象与连接实现

| 工具 | 关键契约 |
| --- | --- |
| `ansa_connection_list` | NASTRAN `CONNECTOR_ENTITY` 和六类连接点；`kind=all/connector/point`；稳定分页 1–200，收集范围最多 10000 项 |
| `ansa_connection_create` | 六类点、有限三维坐标、正直径、两个不同 ANSAPART；`entity_id=0` 自动分配；仅创建连接定义 |
| `ansa_connection_check` | 1–200 个 `SpotweldPoint_Type`；有限正 `distance`，默认 0.1 个模型长度单位；只启用绝对间距重复检查 |
| `ansa_connection_apply` | 一个显式点焊、两个各含单个 CQUAD4 的 Part、新备份和完整卡片条件；生成受控 RBAR 与八个 FE PERIMETER |

`ansa_connection_list` 的每行包含实体引用、类型、名称、坐标、直径、连接归属、`complete` 和 `errors`；缺失归属保留错误，不伪造空集合。`ansa_connection_create` 创建后回读身份、坐标、直径、名称和 Part 顺序，超时后按原 `operation_id` 查询。

`ansa_connection_check` 只支持 NASTRAN 点焊点，原生投影仍可能报告问题；任务成功不代表问题数为零。`ansa_connection_apply` 的范围限定为两个单四边形 Part、正厚度 PSHELL、已定义正密度 MAT1 和九个固定 RBAR 设置；不覆盖其他连接类型、复杂几何或其他 deck。

`ansa_element_change_type` 仅支持 NASTRAN 显式 1–100 个 CBAR 转为同 ID 的 CROD，并使用既有 PROD 和新 `.ansa` 备份。类型改变不代表物理等效；其他转换和 deck 未开放。

## 展示边界

几何、检查、连接和实体工具的当前验收集中在 ANSA 2026.1.0、Windows GUI、单活动目标单模型及已列明的 NASTRAN/ABAQUS 类型。其他版本、其他 deck、多模型写入、全模型检查和复杂关联场景仍需分别验证。
