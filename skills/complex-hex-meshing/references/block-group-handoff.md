# 块组计划与验收记录

在项目工作区按块组、阶段和修订号存放 `plan.yaml` 与 `acceptance.yaml`。在 ANSA 中实施前写计划，回读后写验收记录。下一阶段及相邻块组通过记录找到模型检查点、公共面和原始证据。两份文件由工作流维护，MCP 接收的是按当前工具契约和模型状态解析出的具体调用参数。

填写完成的参考样例见 [i10 块组计划](examples/i10-bore-map-handoff/plan.yaml) 和 [i10 验收记录](examples/i10-bore-map-handoff/acceptance.yaml)。两份文件根据历史试验回填，范围是同一次装配填充中的上部孔座 V3、V4 及其六张接口。i03 的试验作为接口匹配仍需验收质量的先例。使用 i10 原始证据时，将 `<i10-evidence-dir>` 解析为 2026-12-03 原任务的取证目录，按所载哈希和回执 ID 核对文件。i03 的 `runtime/` 路径相对于项目根目录。异地接续时随工作记录移交所需证据，并重新绑定模型与实际实体。

## 块组计划 `plan.yaml`

计划说明当前阶段要完成的工作、不得改动的范围和验收条件。使用设计层的块名和公共面名，配合几何定位。需要执行时，回读当前 CAD 与网格，把这些名字解析为当前模型里的实体 ID。

```yaml
schema_version: 1
group_id: junction
stage: surface  # partition / surface / fill / final
plan_revision: 1
baseline:
  model_file: null
  sha256: null
requires: []      # 前序验收记录、公共面名及所需状态
scope: null       # 目标几何、关联邻块、组外保护与允许返工区
blocks: []        # 块名、几何定位、切分理由、源/目标/侧面、流向、扫掠与穿厚层数
interfaces: []    # 公共面名、两侧角色、逻辑边与整数段数、点位分布、面片拓扑和连接方式
constraints: null # 单位、工程边界、允许的单元类型及已声明的尺寸/质量准则
checks: []        # 检查项名称、范围、通过条件及预期证据
```

模板中的空值是待填项。评审方案可以保留未知；实际执行前补齐当前阶段所需的范围、基线、约束和判据。几何、端盖、公共面离散或判据改变时，创建新的计划修订，保存旧计划和旧记录。工具返回的 `plan_sha256` 按其当前调用契约保存和使用，与这里的工程计划修订分别记录。

用户接受局部 `CPENTA` 时创建新修订，在 `constraints` 记录允许位置及类型，在 `checks` 引用用户确认。只改变允许的单元类型时，可引用几何和接口条件未变的已确认图。影响切面或接续时重新评审。

切分阶段在 `blocks` 和 `interfaces` 写明选定切面、预期块数、公共面和首验块组。STEP 路线在 `checks` 引用同版试切与导出回读，登记源 STEP SHA-256、试切 `plan_sha256`、导出 STEP 路径及 SHA-256、公共面两侧块号。导入前重新核对将使用的文件。导入后刷新模型代次，按实际拓扑重新解析实体 ID。

在 `checks` 写明首验要回答的问题和所需证据。在 `scope` 列出需要试划的块和必须保持的组外边界。首验包含邻块时，在 `interfaces` 写明该邻块提供的双侧证据或共同约束，以及继承已验收节点和分段的顺序。[首验范围规则](../SKILL.md#确定首验问题和最小关联块组)

### 首验写入检查

第一次准备 MapBlock、写边分段、生成面网格或试填前，在本阶段 `acceptance.yaml` 的 `checks` 记录检查结论，引用同版 `plan.yaml` 和下列证据。生成面网格的候选识别也属于写入。

| 核对项 | 通过条件和证据 |
| --- | --- |
| 分块方案 | 引用同版试切及导出共享拓扑回读，或原位切分回执。接续已有闭合分块时引用该版本的实际几何回读。 |
| 当前目标和拓扑 | 引用本次快照的实际绑定、模型代次和 deck。列出首验体块在当前模型中的完整闭合面集，已有 `VOLUME` 时记其 ID。计划涉及的公共面按身份和两侧归属对应到实际拓扑。 |
| 首验问题及调用范围 | 说明首验要验证的事项、显式实体范围、正式目标尺寸、保护范围和允许单元类型。单块可回答时限于单块。验证两侧连接时列出必要邻块及公共面。执行调用的范围须与记录一致。 |
| 评审及授权 | 需要评审时引用同修订的图和用户确认。已确认的换模授权对应拟导入文件。预计试划可能产生未允许的 `CPENTA` 等混合单元时，先取得涉及区域及单元类型的用户决定。 |

1. 从启用受控任务后的成功 `ansa_mesh_scope_read`、MapBlock 计划或原生回读，取与当前窗口和模型代次一致的 `operation_id`。已有 VOLUME 可用 `ansa_mesh_map_block_inspect`。新版提议中的读回应发生在上一次受控写入结束后。
2. 用 `ansa_hex_workflow(action="propose", review.phase="mesh")` 提交计划修订、YAML 哈希、明确的 `face_ids` / `volume_ids`、`readback_operations`、正式 `target_length` 和摘要。需出图时同时提交 PNG 和哈希。已确认局部混合时，将批准范围限定在本提议的实体组，设置 `allow_cpenta=true`，在计划中标出位置和理由。换模后的首次提议引用 `switch` 批准的同一版 YAML，ANSA 导入后取得的新实体 ID 记在验收记录。
   - 直线扫掠一次批准一个合并组。先取得 `ansa_mesh_sweep_prepare` 的就绪回执，用 `ansa_mesh_evidence_page` 读取 `groups`。用 `ansa_mesh_scope_read(entity_type="FACE")` 读取源壳所属完整主 Macro，若回执分页，再取 `macros`。把以上操作 ID 全部列入 `readback_operations`。
   - `face_ids` 覆盖源 Macro 的全部 FACE，`shell_ids` 与该组一致，`volume_ids` 留空。除下述预检明确标记的纯 FE 组外，没有可核实的 FACE 归属时停止。需要冻结源壳须显式提议 `freeze_source=true`。按批准组的方向、距离、层数、属性、源指纹与冻结选项执行。下一组在前组写入完成后重新预检和申请确认。
3. 用户在当前绑定面板确认。用 `status` 核对同一个 `review_id` 已为 `approved`，记录 `passed`，在 `evidence.operations` 写入实际 `operation_id` 和提交范围，再执行原生调用。MapBlock 准备后新增 VOLUME 时先回读并为新的填充范围提议。受控写入按顺序提交，结果未知时查询原任务。范围、绑定或模型代次变化时更新回读和提议。
4. 有缺项时记录 `incomplete` 与缺口，停在对应阶段。范围未经专用工具覆盖或需要脚本时，保留证据和当前受控状态。完成本次受控任务后，用 `phase="finish"` 请用户在同一面板确认结束，再按交付步骤同窗重开。

## 验收记录 `acceptance.yaml`

按同一组、阶段和计划修订记录结果。链接 MCP 原始回执、独立模型回读、剖面、质量报告和检查点，保留原始证据。写入调用前记录本次 `operation_id` 与提交范围，收到后补 `task_id`。结果不确定时沿原任务查询并回读模型，据此更新记录。

```yaml
schema_version: 1
group_id: junction
stage: surface
plan_revision: 1
status: incomplete  # passed / failed / incomplete
checkpoint:
  model_file: null
  sha256: null
evidence:
  execution_context: null  # 实际目标绑定、模型代次和 deck
  operations: []           # operation_id、task_id 及回执或台账引用
  reports: []              # 原生回读、截图和质量报告引用
checks: []                 # 对应计划检查项、实测值、结论、证据引用
interfaces: []             # 公共面名、实际范围与离散、状态、证据引用
remaining: []              # 未完成项或返工范围
```

该阶段的必要检查通过后，在本次 ANSA 会话中可记为 `passed` 并接续。需跨会话恢复时同时提供可复用的 `.ansa` 检查点。部分结果或未知项保留 `incomplete`，发现不满足判据的项记为 `failed`。填充成功回执、质量单项通过和整件完成各自保留对应的证据与范围。最终交付记录同一窗口保存重开的结果。

续划所需的 `checkpoint` 优先引用已经验证、与本阶段结果相符的 `.ansa` 文件。一次操作的写前备份只代表其写前状态。按[备份规则](../../ansa-best-practices/SKILL.md#控制备份数量)保留必要的恢复点，避免为回执重复复制模型。

跨会话恢复先核对部署 schema。在新目标启用保护后，使用 `ansa_hex_workflow` 提议 `phase="restore"`，绑定 YAML 修订、`checkpoint_path`、`checkpoint_sha256` 与全新 `backup_path`。面板确认后，仅调用一次 `ansa_model_open`，传同一路径、`expected_source_sha256`、`preservation="backup"` 和备份路径。核对打开结果、模型新代次、deck、节点和单元连接。旧审批与旧范围不能接续使用。恢复已有 FE 不重新导出 STEP。

纯 FE 直扫仅在预检组给出 `require_fe_only=true` 时省略 FACE 范围。提交该组完整 SHELL、准备与 groups 分页回执，关闭冻结，批准后原样传递分组参数。混合 Macro 壳与独立壳被拒绝时先重新设计一致的源面，不拆分共边组强行执行。NASTRAN 接口需合并时先核对两侧拓扑、原始 GRID 卡和逐对坐标。单独提交 `mesh` 阶段的 `merge_request` 以及 `ansa_node_coordinates` 回执。确认后通过 `ansa_mesh_workflow` 执行完全相同的请求。用 `new_volume_ids` 构造 `VOLUME:<id>` 归属，按完整面片审计，不用案例块名替代原生体编号。

[几何分块评审](../../ansa-partition-review/SKILL.md)在 `partition` 阶段的 `evidence.reports` 引用最终评审 PNG、候选 STEP 及其 SHA-256、试切与导出回读报告。在 `checks` 记录对应修订的用户确认范围及结论，待确认时保留 `incomplete`。ANSA 的端盖、映射和网格品质按后续阶段各自回读。

用户另行要求的 [Gmsh 对比](gmsh-trial.md)结果放入 `evidence.reports`。ANSA 阶段的 `passed`、`checkpoint` 和 `interfaces` 状态以 ANSA 实测为准。

## 如何决定能否接续

1. **切分交面网格。** 完成[首验写入检查](#首验写入检查)。把模型检查点和公共面的几何定位作为下阶段输入。
2. **面网格交填充。** 回读端盖角色、边链分段、面片拓扑和冻结状态。把已确认足以接续的公共面记为 `prepared`，单独记录其冻结状态。两侧分段协调后，可按实际工具契约在邻块生成前冻结需保护的接口。对侧实体未生成时记录单侧证据。
3. **填充交相邻块组。** 相邻块可继承同版计划下已回读且未改动的 `prepared` 公共面。两侧实体可以串行生成，或引用已验收的固定一侧。对要求共形的面核对完整的两侧单元面和实际节点连接后，才记为 `matched`。填充质量按实际单元、范围与项目准则记录。
4. **返工后接续。** 写入开始后暂停引用受影响范围的旧验收和接口状态，保留原记录作为历史。有证据表明未变的组外范围可继续沿用。用新回读确认实际状态。单侧仍可作为固定输入时可记 `prepared`，两侧重新核对通过后恢复 `matched`。同一窗口独立回读通过后即可接续。
5. **跨会话续做。** 核对已保存检查点的文件、当前绑定和模型代次，回读将复用的块及公共面。发现失配时，界定受影响块组、修订计划并重新验证相关项。
