# ANSA 前处理工作流速查

以下工具名用于按能力查找。调用时采用当前宿主实际公开的名称、参数、deck 和范围。可从已加载的专项 Skill 获取更详细的工程步骤。

## 几何诊断与清理

1. 用 `ansa_geometry_select` 或显式范围查询定位面。用 `ansa_model_inspect(action="geometry_check")` 检查 CAD 边界，用 `ansa_geometry_features` 取面和边的几何证据。查看 ANSA 已有孔、圆角或倒角时，用 `ansa_model_features_status` 和 `ansa_model_features_list` 读取识别状态与 Feature 清单。已有清单为空、尚未识别和读取失败分别报告。
2. 新建或刷新 Feature 使用 ANSA 原生 `ansa_model_features_recognize`。`plan` 只读核对 Part、识别类别、已有 Feature 和参数。用户要求「看一下」或「先列候选」时止于只读取证，缺少识别结果时说明证据缺口。仅在任务已授权新识别或刷新时，按有效计划和备份提交 `apply`。原生识别要求纳入已有类别时，任务授权未覆盖的类别须先确认，保留用户指定的 Feature 范围。[原生 Feature 契约](../../../docs/reference/model-features.md#受控特征识别)
3. 需要修改几何时，先列候选、受影响邻域和需保留的孔、配合面、连接与边界。删除明确的独立面时，先用 `ansa_geometry_preview(include_delete_conditions=true)` 取新鲜条件，再按契约调用 `ansa_geometry_delete`。`ansa_hole_fill` 按范围和孔径筛选 ANSA 已识别的圆形 `HOLE 2D`。先查 Part 的 Features 状态，已识别时才提交填孔 `plan`，并在填孔获授权后 `apply`。未识别时按本节原生识别规则处理。指定平面切分先用 `ansa_geometry_partition_plan`，满足前提后调用 `ansa_geometry_partition_apply`。缝隙、短边或相交按缺陷和保护范围选择实际适用的原生操作。
4. 回读目标和相邻拓扑，检查原保护范围和下游网格所需的 CAD 边界。清理与划网格都获授权时，再按最终网格类型进入相应阶段。

## 按名称查找 Part 并划壳网格

例如用户要求给名为 Bracket 的整个 Part 划 5 mm 壳网格。先确认目标窗口、模型代次、deck 和单位。已有明确且有效的 Part 范围时直接进入范围预检，不为凑批次重复查询。

1. 需要模型概况和名称匹配时，用 `ansa_read_batch`。顶层传 `expected_target`、`expected_model`、`deck` 和下列 `reads`。示例操作编号只用于说明，每次新任务使用独立编号。

   ```json
   [
     {"tool":"model_summary","operation_id":"bracket-summary-01"},
     {"tool":"entity_find","operation_id":"bracket-find-01","pattern":"Bracket","match":"exact"}
   ]
   ```

2. 按子项操作编号检查 `data.items`。读取成功项的 `data.result`。若 `result_omitted` 或待定，只查对应原任务。遇到 `partial`，保留成功项，查明失败原因；`not_submitted` 尚无本次回执，不重放整批。缺少决定范围的证据时停在只读阶段。
3. 名称查询可能跨类型、重名或分页。核对 `ANSAPART`、归属及匹配总数。确认 Part 后才查询依赖该 ID 的数据。全局单元总数不能说明目标 Part 是否已有网格。若此时中断，可用上述两个操作编号恢复摘要和候选，仍需核对范围。
4. 已有网格时，转到[已有壳网格重划](#已有壳网格重划)或按保护要求补划。整 Part 无 FE 且符合初划条件时，用 `ansa_batchmesh_shell(action="plan")`。填入核实的 `part_ids`、不重名的 Session 名称 `name`、所需 `element_type` 和 `time_limit_minutes`。仅当单位为 mm 时，5 mm 才直接填 `target_length=5`。基础初划不配置额外 Feature Treatment。
   获准执行且计划仍有效时，沿用计划参数，用独立操作编号提交 `apply`。将返回的 `plan_sha256` 填入 `expected_plan_sha256`，并提供新的绝对 `.ansa` 备份路径 `backup_path`。不得为通过预检自行允许拓扑变化。
5. 回读目标 Part 的单元类型、尺寸和质量。需要观察孔周走向时，从新回读中选取同一区域的 SHELL，用 `ansa_view_capture` 的 `focus` 取景。缺少 FE 画面时保留已验证的数值，标出未能判断的局部走向。

## 壳网格初划

1. 确认是常规初次壳网格，定位范围并核对已有 FE、模型单位、目标尺寸、单元类型与特征处理。对满足当前前提的整 Part，用 `ansa_batchmesh_shell` 先 `plan` 再 `apply`。
2. 复用命名 Session 或设置 Feature Treatment 时，按[Feature 与 Batch Session](#feature-与-batch-session)确定配置和实际执行范围。整 Part 初划和 Session 执行均须核对已有 FE 条件。
3. 只补裸 FACE 或 Macro 时显式分清待划面与保留网格。已有部分 FE 时先备份，核对需保留的网格及共享周界，冻结适用范围并回读。再按当前版本已核实能限定待划范围的 ANSA 原生 Batch Mesh 方式补划，回读旧网格与公共节点。当前公开的 `ansa_batchmesh_shell` 和 `ansa_batchmesh_run` 会拒绝目标 Part 已有 FE，即使网格已冻结。原生操作的范围或保护条件无法确认时，保留待划范围和缺项。
4. 回读目标 FACE 覆盖、单元类型与尺寸，检查约定的质量。若最终目标是结构化体网格，先用其工作流协调源面、公共边和种子，再选匹配的面网格方法。

### Feature 与 Batch Session

1. 用 `ansa_model_features_status` 查识别状态，再用 `ansa_model_features_list` 确认目标 Part、Feature 和直接 FACE。需要核对网格后的 Feature 归属时，在清单查询中指定 `include_contents=true`，读取 `cad_contents` 与已验证的 `attached_fe`。单元形状、连接和质量另行回读。
2. 同类特征共用的过滤条件和规则顺序用 `ansa_batchmesh_session` 管理。按工具契约读取规则、Treatment 及引用关系。`ansa_feature_treatment` 在 NASTRAN 支持限定的圆形 `HOLE 2D` 和 `FILLET` 实例，执行前核对特征与网格状态。用户只要求设置规则时，交付配置回读或工具返回的待验状态，例如 `submitted_unverified`。
3. 用户要求网格实际变化时，再核对执行范围。`ansa_batchmesh_run` 作用于整个 Session 的 Part 成员，单特征规则的配置范围与实际运行范围分别记录。当只有整个 Session 可运行而授权仅限局部时，停在配置或方案阶段。执行获授权后，核对实际孔周节点、环带连接或圆角行数，并检查受影响邻域和组外保护。

## 已有壳网格重划

1. 用 `ansa_mesh_faces` 或适用的 `ansa_mesh_scope_read` 回读目标、完整 Macro、相邻面、周界及冻结状态。把支承面、公共节点、已有特征网格与连接作为保护条件。
2. 保持现有周界与分段时，核对 `remesh_existing` 对 1–4 个完整平面单 FACE Macro、线性 CONS 和已有一阶壳网格的限制。明确允许按目标长度调整周界时，核对 `remesh_by_length` 及所有受影响共享 CONS 的邻面。该模式可覆盖部分曲面，但会调整周界和替换旧壳网格。保周界要求超出当前工具范围时，按原约束报告缺项。[壳网格重划契约](../../../docs/reference/surface-remesh.md)
3. 回读尺寸、覆盖、周界、邻面及范围外保持，再检查约定的质量。仅局部质量异常时，可先按质量流程定位原因，选择已有局部修复或重划路径。

## 结构化体网格

对复杂几何的设计、试划、续划或返工，按 Skill 名 `complex-hex-meshing` 加载专项流程。用宿主的技能发现或文件读取能力定位该 Skill。若工作区有共同发行的 `skills/` 目录，可直接读取其中的 `complex-hex-meshing/SKILL.md`。专项 Skill 暂不可读时，下列步骤用于形成初步方案、验证目标和工具适用性，复杂任务的评审和模型写入待专项流程可用后接续。

1. 核对对称性、几何约束及允许的单元类型。规划整件体块及公共面，确定按正式目标尺寸验证的单块或最小关联块组。续划先核对块组计划、验收记录和模型检查点。
2. 根据模型状态选择入口。六面 CAD 或明确矩形组合分别核对 `ansa_mesh_map_block_prepare` 或 `ansa_mesh_map_blocks_prepare`。现有 MapBlock 先用 `ansa_mesh_map_block_inspect` 读取端盖、侧面、分段和状态。需调整时核对 `ansa_mesh_map_block_caps` 的前提，就绪后用 `ansa_mesh_map_block_fill`。有明确源面、方向、距离和层数时核对 `ansa_mesh_sweep`。已有兼容面边界时核对当前 deck 对 `ansa_mesh_cad_map` 或 `ansa_mesh_hex_map` 的支持。
3. 协调共形公共面、源面和侧壁后再冻结或填充。先验证核心，再按完整体块向外推进。每组检查实际单元类型、双侧单元面连接、几何覆盖与质量，并留下能接续的检查点和未完成项。

## 指定类型的体网格

确认用户需要的单元类型、封闭体范围、材料／属性和边界网格。如果只说「体网格」而类型会影响结果，先根据上下文或用户意图确定。对明确要求四面体且满足当前受限盒体契约的模型，可用 `ansa_mesh_volume` 执行其原生 TETRA RAPID 路径。其他几何或指定生成器按当前支持范围核对，回读实际类型、归属、覆盖和质量。

## 网格质量

1. 用 `ansa_mesh_quality_report` 按任务范围、单元族、分析类型和适用准则生成只读报告。一般检查可使用当前有效准则，记录准则来源、已查范围及未知项。项目验收或按阈值修复时，先核对已获认可的工程准则。缺失、关闭或无法量测的指标记为未知。锐边、自由节点、组间相交和结构化接口各按专项工具契约核对。
2. 用 `ansa_mesh_quality_page` 读取所需明细。用户明确要求在 ANSA 中定位时，再对新鲜显式范围用 `ansa_mesh_quality_locate`，回读显示结果。定位改变的可见集合只用于展示，复查沿用用户原来指定的范围，明确要求检查可见集合的任务按其指定执行。
3. 已授权修复时，从实际失败位置取得新鲜的局部质量报告。按范围、允许移动的节点、位移上限和备份要求提交 `ansa_mesh_quality_repair`。共有接口或网格流向失配时回到分块、源面或重划方案。修复调用结束后按原工程范围和同一准则复查。重新划分产生新单元时，从原 CAD 或 Part 范围重新定位单元，再比较失败与未知项。 [网格质量契约](../../../docs/reference/mesh-quality.md)
