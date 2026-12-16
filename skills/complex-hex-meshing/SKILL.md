---
name: complex-hex-meshing
description: >-
  为复杂实体 CAD 设计、评审、试划、续划和修复结构化六面体有限元网格。未划网格的 ANSA 几何先准备同版 STEP，用 CadQuery/OpenCascade 试切。已有部分网格或受保护接口时，在原模型限定范围试切。先核对对称性、规划体块与公共面，再在已绑定的 ANSA 窗口按正式目标尺寸验证首验范围。适用于 ANSA MapBlock、映射和扫掠。
---

# 复杂几何六面体网格划分

按下列八阶段推进。每次只读取当前阶段及其链接的依据。当前阶段通过后，再进入下一阶段。跳过不适用阶段时记录理由，不因工具可用而提前探索后续阶段。执行工具以当前 MCP schema、返回值和[工具参考](../../docs/tools.md)为准，不读取仓库内部实现脚本推断调用方式。

核心顺序是先确定整件或代表域并规划体块、公共面，再验证决定流向的最小关联块组，之后按完整块扩展。未划网格且需要分块时，在同版 STEP 副本试切。已有 FE、冻结或受保护接口时，限定在当前 ANSA 模型原位试切。已有闭合分块时，从原生回读接续。CAD/Gmsh 试划不替代 ANSA 原生验收。用户未指定单元类型时以全六面体为目标。任何 `CPENTA` 需先获用户明确许可。

ANSA 写操作遵循[已连接窗口与备份规则](../ansa-best-practices/SKILL.md#使用已连接的-ansa-窗口)。核对目标后启用 `ansa_hex_workflow(action="begin")`。换模、切分和网格写入按阶段提出并在绑定面板确认。超时或结果未知时查询原任务并独立回读，不换标识重放。缺少当前部署工具时报告能力缺口，不用内部脚本绕过。

## 1. 连接基线

先核对当前工具组能否完成本阶段。复杂六面体写入使用提供 `ansa_hex_workflow` 的 `volume-mesh` 或 `full`。缺少控制入口时保留可完成的只读分析，不绕过面板评审。按[只读结果复用规则](../ansa-best-practices/SKILL.md#复用只读结果)合并独立的摘要、名称或清单查询。几何切分、分段调整、冻结和填充依赖前一步回读，逐步执行。

**操作**　`ansa_connection_status`、`ansa_model_snapshot`。写任务在确认目标后启用 `ansa_hex_workflow(action="begin")`。单实体 STEP 用 `ansa_cad_partition(action="symmetry")` 核对候选。

**通过依据**　实例、会话、模型代次、deck、单位、实体范围和相邻体均与任务一致。记录几何与工程边界。检查镜面、旋转周期及回转特征，并把几何对称性与材料、连接、载荷和约束分别判断。证据不足时保留整件范围。

**未通过时**　绑定或快照不一致时停止，不写模型。回到本阶段重绑和取证。对称性未知时不缩小为代表域。

### 确定处理范围

续划时核对当前模型与已验证检查点。对称、代表域和约束的完整规则见[阶段细节](references/workflow-details.md#确定处理范围)。

## 2. 分析选案

**操作**　按范围用 `ansa_mesh_scope_read` 等只读工具。切面、流向或过渡不明确时，按需读取[网格工程案例库](../mesh-case-library/SKILL.md)及其[几何索引](../mesh-case-library/features.md)。分块方法表见[分块与过渡参考](references/partition-patterns.md)。仅在需要时查阅[候选切面与接口规划](references/sweep-and-interface-planning.md)。三向交接、多块扫掠方向和整数分段可对照 [C033](../mesh-case-library/cases/C033.md)。案例用于形成候选，不替代本件回读。

多块方向按各块稳定端面、目标层向和接口共同确定，不能仅按最长边或自动方向建议选取。公共边要逐段协调两侧节点数；总段数相等不代表边链对应。圆弧分片、单 HOT POINT 或疑似周期缝不满足普通开边链假设时，先明确端面拓扑和分段责任。C033 还记录纯 FE 网格续划与接口审计：参数必须绑定相应 FE 检查点；拓扑、质量和 CAD 几何分别报告，某项未完成不覆盖另一项已经取得的结论。

**通过依据**　`plan.yaml` 写明整件或代表域、块邻接、候选切面与扫掠方向、公共面、保护范围、首验问题和失败后退路。首验范围限于能回答该问题的最小关联块组。只在用户明确要求独立对比时考虑可选 Gmsh。

**未通过时**　关键几何或工程约束缺证据时留在本阶段，补充会改变决策的回读或询问用户。不以更多案例替代证据。常规任务跳过案例制作 Skill、内部底稿和插件开发脚本。

### 确定首验问题和最小关联块组

选择依据与块组规则见[阶段细节](references/workflow-details.md#确定首验问题和最小关联块组)。

## 3. 分块

**操作**　干净 STEP 用 `ansa_cad_partition` 先 `preview`，再用同一指纹 `export`，评审时加 `prepare_review=true`。已有 FE 或受保护接口时只在当前模型用 `ansa_geometry_partition_plan`，按 `partition` 阶段确认后用 `ansa_geometry_partition_apply` 逐刀执行。见[试切与实施](references/workflow-details.md#试切与实施)。

**通过依据**　同版 `plan.yaml` 对应实际试切。体块闭合且完整，外形、分割和公共面符合计划。STEP 路线记录源/导出文件 SHA-256、试切指纹及共享拓扑回读。原位路线逐刀回读。留下可导入或可在原模型落实的确定修订。

**未通过时**　几何、闭合或公共面不符时回到本阶段调整候选。工具缺失或缺少写入授权时停在当前修订，报告缺项，不转入评审导入或网格写入。

## 4. 评审导入

**操作**　有实质切面、扫掠、保护范围或邻块接续取舍时，按[分块评审 Skill](../ansa-partition-review/SKILL.md)交接。只读评审可在此结束任务。换模用 `ansa_hex_workflow(action="propose")` 提交 `review.phase="switch"`。按[同窗口导入步骤](../ansa-view-and-partition/SKILL.md#3-在同一窗口导入试切-step)，获批后依次执行 `ansa_model_new`、快照和 `ansa_model_import`。

**通过依据**　所需评审图、`plan.yaml` 和试切为同一修订且已确认。导入前核对获准文件及 SHA-256，按确认范围备份并导入，随后记录新模型代次。无需评审或导入时记录跳过理由。

**未通过时**　用 `action="status"` 查原提议。`pending` 时看 `review_delivered`，送达后等待面板确认。`stale` 时回到阶段 1，重新核对再提议。方案修改返回阶段 2/3。导入文件或回执不符时停在本阶段，先查原任务和当前模型，不开始网格写入。

### 复杂分块判据

切面位置、每块扫掠方式和相邻块接续均明确且方案未变时可按常规推进。存在会改变这些决定的实质取舍时评审。完整规则见[阶段细节](references/workflow-details.md#复杂分块判据)。

## 5. 原生回读

导入、切分或返工后，从新拓扑建立块、FACE、CONS 与公共面的对应关系。即使模型代次未变，也不能直接沿用旧编号。只读中断时可用 `reuse_operation_ids` 找回 `ansa_mesh_scope_read` 原选择；冻结前重新读取范围指纹，修改分段后重读实际段数和关联边。准备后按实际 VOLUME 再做端盖和侧面核对。

**操作**　`ansa_model_snapshot`、`ansa_mesh_scope_read`、`ansa_mesh_map_block_inspect`、`ansa_mesh_block_plan`、`ansa_mesh_seed_read`，按当前几何和部署能力选用。

**通过依据**　当前 ANSA 的实际体域、FACE、CONS、端盖和公共面与获准计划逐项对应。每个候选块的源面、目标面、侧面及方向明确，公共边链与整数分段协调。自动源/目标分组只是候选。按流向、边链、层数、节距和相邻接口核对是否有更合适的面组。仅以 STEP 拓扑不能代替 ANSA 回读。

**未通过时**　实际拓扑与计划不符时返回阶段 3。端盖、角色或分段未明时留在本阶段，协调并重新回读。任何冻结或填充前都必须通过源面/目标面/侧面核对。

<a id="3-对齐源面与整数分段"></a>
<a id="3-对齐源面目标面与整数分段"></a>
### 对齐源面、目标面与整数分段

细化步骤见[阶段细节](references/workflow-details.md#3-对齐源面目标面与整数分段)。

## 6. 首验面网格

分段建议不能代替原生快照。使用 `ansa_mesh_seed_apply` 前从 `ansa_mesh_seed_read` 取得 `expected_seed_snapshot_sha256` 所需的指纹。首次分段用 `assignments`，编辑已有周界用 `edit`，两者互斥。编辑时还需对同组 CONS 调用 `ansa_mesh_scope_read(entity_type="CONS")`，把 `scope_sha256` 填入 `edit.expected_scope_sha256`。对齐时两次读取都覆盖参考 CONS。

**操作**　首次修改前完成[首验写入检查](references/block-group-handoff.md#首验写入检查)，用 `ansa_hex_workflow` 提交该修订并取得面板确认。按需使用 `ansa_mesh_seed_apply`、`ansa_mesh_mapped_surface` 或相应的 ANSA 原生面网格工具。

**通过依据**　只写计划列明的单块或最小关联块组，采用正式目标尺寸。回读实际单元类型、孔周/圆弧离散、流向、尺寸过渡、角部质量和接口状态。共形面记录为 `prepared` 或在双侧完整证据通过后记录为 `matched`。

**局部验收**　从新生成的 SHELL 中选择孔周、角部或接口两侧的代表范围，按[原生取景步骤](../ansa-view-and-partition/references/capture-view.md#标准入口)核对 FE 走向。FACE 分区线不能证明已生成网格。若边界被裁切，补全景或换观察方向。若两侧画面看似连续，仍须按实际节点和完整单元面验证连接。

**未通过时**　局部边链或端盖问题返回阶段 5。流向、薄余域或系统性畸变返回阶段 2/3。按缺陷机制最多做一次针对性调整。相同缺陷重复且无新证据时结束该分支并重做方案。

## 7. 填充接口

分块读数中的 `axis_sweep_candidates` 只按边界给出方向。对复合端盖先消去内边，再逐条核对两端侧边链总段数。任一冲突或奇数外圈都先改布局。三边弧肋检查尖端切向，试用中心交点连至三边分割点，逐片核对转向、局部角度及弦线带来的体积偏差。疑似周期缝先核对两圈与接缝端点，实心圆台可从多段圆周侧设计 O-grid，闭合单边不套用开边节点计数。详见[复合端盖、三边域与疑似周期缝](../../docs/reference/structured-meshing.md#复合端盖三边域与疑似周期缝)。

对导入后保留配对 FACE 的块组，在 `ansa_mesh_interface_faces` 加 `face_blocks` 与 `target_length`，逐组核对继承的固定边、冲突和候选端面。三边端盖先设计四边网格，禁止默认转成 CPENTA。已填且共享原生 FACE 的块用 `ansa_mesh_interface_audit(volume_ids=…)` 核对共节点。异常块只作定位，先保护公共面，再决定局部撤回或关联组重建。详见[多块协调与局部返工](../../docs/reference/structured-meshing.md#多块协调与局部返工)。

**共享面处理顺序**（先核对当前部署的工具清单）

1. 未铺网时用 `ansa_mesh_interface_faces` 检查分块。几何重合且共用完整 CONS 的两张 FACE，确认属性与保留策略后才可用 `ansa_geometry_remove_double`。原生正负分组不对应列表顺序。按返回的保留面更新两块边界，丢弃旧 CONS、分段与面组引用并重读。非共边面不能直接套用。
2. 实心圆面、孔环和体块 O-grid 要分开。四弧实心圆面用 `ansa_mesh_circular`，先协调相邻边段数，核对外围节点链、弦高和走向。公共面只铺一次。
3. 完整面网格用 `ansa_mesh_regions`。此时 face_blocks 的相邻两组须复用公共 FACE ID。先查 ready、errors、接口和闭合性；已有 VOLUME 只验证。检测体域后按实际边界映射更新块编号。临时三角面网格不得直接当作全六面体源面。
4. 上述三个写入工具均须先 plan，再按[工具契约](../../docs/reference/structured-meshing.md#重复面圆面和体域)单独提请 mesh 评审。只引用本次 plan 的 operation_id，FACE 取 review_face_ids，取得批准再按原参数、原生计划哈希、新备份路径执行一次。失败保留现场，查原任务。

分块 STEP 进入 ANSA 后，先用 `ansa_mesh_interface_faces` 核对同边界候选及范围外邻面。逐对确认同一几何域和唯一铺网责任，防止双层壳。缺少实体属性时，NASTRAN 可从已有 MAT1 单独评审 `ansa_mesh_solid_property`。完整单块的端盖若由多个平移对应的矩形拼成，检查 `ansa_mesh_map_block_compound`，单独回读端盖再申请填充。详见[接口、属性与复合端盖](../../docs/reference/structured-meshing.md#接口属性与复合端盖)。

**操作**　按块类型使用 `ansa_mesh_map_block_prepare`、`ansa_mesh_map_block_fill`、`ansa_mesh_sweep_prepare`、`ansa_mesh_sweep` 和 `ansa_mesh_map_block_inspect`。每个受控写入沿用块组检查点、授权和独立回读。

**通过依据**　先逐块复核 `master/slave/round` 与端盖、共享边段数和面网格。通过预检后再填充。逐块回读体域、单元和公共面。单侧可继承但尚无对侧实体的接口为 `prepared`。仅在两侧完整单元面和节点连接核对通过后记为 `matched`。组外已验收边界保持受保护。

**未通过时**　填充诊断或原任务未终止时先查询和回读，不盲目重放。接口冲突只返工受影响块组并暂停复用其旧状态。切面/方向缺陷回到阶段 2/3，分段/端盖缺陷回到阶段 5。续划与恢复细节见下节。

### MapBlock 执行与续划

先读对应组的[续划、返工及原任务恢复规则](references/workflow-details.md#mapblock-执行与续划)。

## 8. 质量保存

**操作**　`ansa_mesh_quality_report`、`ansa_mesh_interface_audit`、`ansa_model_save` / `ansa_model_save_current`、`ansa_task_query`。保存后用 `ansa_hex_workflow(action="propose")` 提交 `review.phase="finish"`，等待面板确认。

**通过依据**　按项目给定准则核对单元类型、正体积、质量指标、问题单元位置、完整内部公共面连接、外表面覆盖及空域/重叠/重复。代表域需有整件复制的授权和接缝证据，否则只报告代表域范围。保存 `.ansa`，在绑定窗口结束受控任务后重开并独立回读。

**未通过时**　质量缺陷返回阶段 6/7 或按缺陷机制返回阶段 2/3。保存、重开或回读未通过时保留检查点，记录 `incomplete` 并修复本阶段，不报告为完成。超时或未知状态查询原任务。

实际画面仅使用绑定窗口的 [`ansa_view_capture`](../ansa-view-and-partition/references/capture-view.md#标准入口)。缺少画布时保留已取得的拓扑回读，依赖像素的验收项标为 `incomplete`。截图、视角切换和失败恢复不调用 Computer Use。

每组计划、验收、回执和检查点按[块组交接格式](references/block-group-handoff.md)记录。只复用同一修订且证据证明未变的结果。全流程图和详细规则按需查阅[阶段细节](references/workflow-details.md)。
