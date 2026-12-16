---
name: ansa-best-practices
description: >-
  ANSA 有限元前处理的统一工作流入口。用户只描述需求时，依据预期结果、模型现状和可用 MCP 工具选择工作流。适用于查看模型、几何检查与清理、干净 STEP 的 CadQuery/OpenCascade 切分、特征处理、壳网格初划与重划、结构化六面体与扫掠、体网格及网格质量检查和修复。也适用于组合任务、续做任务以及不知道该用哪个 ANSA Skill 或工具时。ANSA preprocessing workflow router for STEP partition, geometry cleanup, shell meshing, structured hexahedral meshing, and mesh quality.
---

# ANSA 前处理工作流导览

从用户要交付的结果选工作流。用当前模型和工具契约确认适用性后，直接执行已授权且具备前提的步骤。多个目标按工程依赖串联，每步回读结果后再进入下一步。

## 先确定目标和起始状态

1. 判断任务要查看、出方案、设置规则、修改模型还是继续已有任务。按用户明确的交付物和实体范围选择几何、壳网格、体网格或质量流程。Map、公共面和块组可出现在不同任务中，结合已有模型和请求确认其用途。只有交付物仍不明确且会改变执行路线时才询问。
2. 有 ANSA MCP 时，从实际工具清单识别可用操作，使用当前公开的工具名和 schema。优先用 `ansa_connection_status` 和 `ansa_model_snapshot` 核对连接目标、模型和 deck，再按任务读取单位、Part、FACE 和网格状态。名称、尺寸和位置用于定位实体。续做时先核对已有检查点及待接续范围。
3. 用户要求「看一下」「先列候选」或只出方案时，以只读工具取证。普通检查保留当前显示；明确要求在 ANSA 定位时，可以改变显示并回读。后续检查按用户指定的全模型、Part 或显式实体范围执行，只有用户明确以当前可见对象为范围时才使用 `visible`。关键范围或工程要求无法从模型与上下文确定时，只询问会改变结果的那一项。已授权的常规操作在工具前提满足后继续执行。

## 复用只读结果

先看本次连接公开的工具和参数。没有批量入口时按需使用单项工具；没有 `reuse_operation_ids` 时只重查缺少的证据。工具缺失不改变审批、备份或验收要求。见[按名称查找 Part 并划壳网格](references/workflows.md#按名称查找-part-并划壳网格)。

同一模型上需要多个独立查询时，优先用 `ansa_read_batch` 合并模型摘要、名称查找、实体清单或已知 ID 的单实体读取。共用目标、模型代次和 deck，每项单独设置 operation_id。依赖查找结果的操作留到下一步。逐项检查 `data.items`，区分未提交、待定和失败，结果省略时查原任务。写入继续走专用工具。

同一只读阶段保留目标、模型代次、deck 和关键查询的 operation_id。续做时先处理未决任务，再用 `ansa_model_snapshot` 的 `reuse_operation_ids` 恢复最多 8 个不同的原操作。批量和复用支持的来源有区别。

| 原操作 | 可批量提交 | 可从快照恢复 |
| --- | --- | --- |
| `ansa_model_summary` | 是 | 统计及缺项 |
| `ansa_entity_list`、`ansa_entity_find` | 是 | 原页按类型分组的 ID |
| `ansa_entity_get` | 是 | 否，需要字段时查原回执或重新读取 |
| `ansa_mesh_scope_read` | 否 | 仅原始选择，不含邻域和指纹 |

按 `data.reuse[].operation_id` 找回对应项。`hint_only` 仅供定位；有 `reason` 时不使用该项。遇到 `write_since_read` 先核实后续写任务，再重读受影响范围。手工编辑、外部脚本修改、换模或切换窗口后重新定位。写前按专用工具重新取得所需条件。

## 局部视觉核对

观察孔周、分块接口或质量缺陷时，先从当前模型或有效报告中核对目标。若 `ansa_view_capture` 支持 `focus`，传入 deck、entity_type 和 entity_ids，对已显示的 FACE、SHELL 或 SOLID 取景。核对返回的包围盒、相机恢复状态和实际像素。隐藏时先确认是否允许改变显隐。遮挡或裁切时换角度或补全景。用 FE 画面判断网格走向，用原生数据核对单元质量、节点连接和数量。

## 使用已连接的 ANSA 窗口

- 先看当前 MCP 工具组的初始化提示和已公开工具。缺少某个入口时，核对工具组及[选用表](../../docs/tools.md#工具组配置)，不要猜旧工具名或直接改走脚本。
- 初划前先区分整 Part 无 FE、未划映射源面和已有一阶壳。分别考虑 `ansa_batchmesh_shell`、`ansa_mesh_mapped_surface` 和 `ansa_mesh_surface_remesh`。已有命名 Session 用 `ansa_batchmesh_run`。已有 MapBlock 在冻结或填充前必须用 `ansa_mesh_map_block_inspect` 回读端盖和侧面，按预期流向及共享边分段核对。

- 安装、升级或工具缺失时，用 `ansa_connection_status` 对照实际工具组、前端、共享后端和目标窗口桥接修订号。缺失项按未知处理。源码、安装检查和当前运行进程分别核对，避免在版本不一致时依赖新增功能。
- 长任务用原编号调用 `ansa_task_query`。`running` 时可读取 `data.progress.stage` 和 `entered_at_ms`，只报告最近观测阶段。短阶段可能漏采，长调用可能暂停刷新。不要估算完成百分比，不因进度不变而重新提交。详情见[任务契约](../../docs/reference/tasks-api.md)。

- 用户要求新开并导入时，按[窗口选择与退出](../../docs/reference/operations.md#窗口选择与退出)启动，用原编号查状态并按 `launch_id` 核对窗口。多个窗口且目标不明确时，列出模型路径、PID 和 deck 让用户选，用最新令牌调用 `ansa_target_select`。不按前台焦点、列表顺序或同名文件猜测。
- 优先使用无弹窗原生 API。先约定保存策略，CAD 导入显式使用 `replace` 并备份，回读模型代次、路径、面数和面积。必须人工确认时暂停并说明原因。退出专用实例使用 `ansa_instance_exit` 并独立核对备份和退出状态，不模拟按键、不关闭系统窗口、不强杀。多 Agent 协作须事先取得用户明确同意，同一模型保持单写。

- 把用户已绑定的 `active_target` 作为本任务的执行目标。备份、切分、导入、划分和回读都沿用这个窗口。连接丢失时查询原任务并恢复该窗口的绑定。需要新建数据库时，在同一窗口调用 `ansa_model_new`，随后重新读取模型代次。另启 ANSA 或切换实例仅用于用户明确要求的独立任务。
- **继续操作当前模型。** 首次写入前备份当前状态，包括未保存的改动。写入工具自带备份时，用它生成这份备份。脚本等操作不代建备份时，用 `ansa_model_autosave` 保存当前内存状态并核对回执。后续操作按各自契约提供新备份路径。
- **导出或导入 STEP。** 未划网格的目标需要外部试切时，按[源 STEP 三态](../ansa-view-and-partition/SKILL.md#准备未划网格几何的源-step)处理。已有同版 STEP 时复用；需要从 ANSA 导出时，由用户在绑定窗口确认 `SaveFileAsStep` 的原生 `Output Parameters` 弹窗，并沿原任务回读；无人值守且没有可核对的源 STEP 时说明阻塞。导入选定分块 STEP 时，授权可与评审一次确认。按[同窗口导入步骤](../ansa-view-and-partition/SKILL.md#3-在同一窗口导入试切-step)备份当前模型、新建空模型、再导入。当前模型已有部分 FE、冻结或已播种接口时，沿用原模型的受控局部试切。

### 网格流程只使用原生视图证据

- 绑定窗口的视图取证使用专用 `ansa_view_capture`。传入新的 `operation_id`、最新 `expected_target` 和 `expected_model`，以 `view="current"`（默认）、`"front"`、`"left"`、`"top"` 或 `"isometric"` 取得原生画布。回执排队时沿原任务调用 `ansa_task_query`，成功证据须包含 MCP `image/png` 像素及可核对目标、模型和视图的元数据；回包没有 ANSA 图像文件路径，单张 PNG 受 384 KiB 和 1 MiB 桥接帧预算约束。
- 实体显隐沿用 `ansa_model_inspect(action="visibility_snapshot")` 和 `ansa_model_inspect(action="entity_visibility")`。需要剖面时，把经核验的同版 STEP 交给外部 CAD；外部 CAD 只能证明 CAD 几何。已划 FE 的网格流、单元形状或接口判断缺少绑定窗口画布像素时标为 `incomplete`。
- 网格流程的视角切换、原生弹窗确认、视图失败和恢复都只使用 MCP 原生入口及绑定窗口内操作。Computer Use、桌面截图和 GUI 自动化不得参与，也不得作为失败降级。旧部署只可用[当前画布兼容脚本](../ansa-view-and-partition/references/capture-view.md#旧部署兼容路径)从 MCP 原生脚本取得当前视图。

### 控制备份数量

- 把本任务的备份写到一个专用目录，并记录路径与用途。常规交接保留一份初始状态备份，只有需要中断续做或经过新的回退边界时才保留最近的可用检查点。最终 `.ansa` 单独保存。优先把已验证的工具备份用作检查点，避免对同一状态再做一次 `autosave` 或另存。
- 只读检查、CAD 副本试切和无模型写入的计划无需 `.ansa` 备份。工具要求的新备份照常生成，集中存放，不为每个阶段额外复制。最终验收后，仅在清理已获授权时移除本任务创建且已无恢复或交接引用的临时副本。保留原文件、最终成果和仍与未结任务关联的备份。

## 确认 MCP 的 Python 环境

- 已连接 ANSA MCP 时，直接调用当前宿主公开的工具。外部 MCP 的 Python 由该服务配置的 `command` 决定。
- 安装、重新配置或运行依赖本项目包的本地诊断时，用该安装的解释器绝对路径。源码安装使用 `<源码根目录>/.venv/Scripts/python.exe`，发行安装使用 `mcp-config.json` 里的 `command`。用同一解释器安装并检查依赖。ANSA 原生脚本由 ANSA 自身的 Python 执行，外部 STEP 工具按需使用 `--cad-python` 指定的 CAD 环境。见[安装说明](../../docs/installation.md#源码开发安装)。

## 结构化六面体先确定处理范围

1. 规划复杂实体切分时，先做只读几何对称性预检。对干净的单实体 STEP，从 `ansa_cad_partition` 的实际 schema 选择对称性操作。对已加载模型，用当前几何、截面和相邻关系核对候选变换。
2. 在第一刀前记录镜面或轴线、周期角、容差、变换后的几何对应和待查项。确认后比较整件与代表域，并标出接缝。证据不足时按整件规划。几何对应和半模型求解所需的工程条件分别核对。
3. 加载[复杂六面体网格 Skill](../complex-hex-meshing/SKILL.md)。需分块的无 FE 几何先用同版 STEP 副本试切，评审及导入前核对共享拓扑。首次写网格前完成[首验写入检查](../complex-hex-meshing/references/block-group-handoff.md#首验写入检查)，按单块或最小关联块组首验后再扩展。续划从检查点回读当前网格和接缝。

## 选择工作流

| 用户目标和模型状态 | 工作流 |
| --- | --- |
| 看模型、找面、查看已有孔特征或检查几何 | [几何诊断与清理](references/workflows.md#几何诊断与清理)，只读查询和取证。新建或刷新 Feature 走受控的 ANSA 原生识别。 |
| 看复杂件实际画面，或在干净单 solid STEP 上比较候选切面、真试切并导出分块 STEP | 加载 [ansa-view-and-partition](../ansa-view-and-partition/SKILL.md)。绑定窗口视图使用 `ansa_view_capture`，文件级切分使用 `ansa_cad_partition`。 |
| 按[复杂分块判据](../complex-hex-meshing/SKILL.md#复杂分块判据)需要评审，或用户要求几何分块图 | 加载 [ansa-partition-review](../ansa-partition-review/SKILL.md)，交付实际几何分块评审 PNG 与对应计划。需评审的方案经确认再试划。 |
| 继续操作当前模型、保留已有 FE 或冻结公共面、局部返工 | 加载 [ansa-view-and-partition](../ansa-view-and-partition/SKILL.md)，按现有模型的范围和保护条件执行切分、MapBlock 或 rework。 |
| 清除明确的多余面、简化小孔或做指定切分 | [几何诊断与清理](references/workflows.md#几何诊断与清理)，按缺陷和保护范围选择原生操作。 |
| 给尚无 FE 的 Part 第一次划常规面网格 | [壳网格初划](references/workflows.md#壳网格初划)，优先原生 Batch Mesh。 |
| 已有部分网格，保留旧网格并补划裸面 | [壳网格初划](references/workflows.md#壳网格初划)，核对并冻结需保留的网格，按已核实的 ANSA 原生 Batch 范围补划。 |
| 配置圆孔节点、Washer、圆角行数或倒角处理 | [Feature 与 Batch Session](references/workflows.md#feature-与-batch-session)，按 Session 规则或受支持的实例覆盖处理。 |
| 已有面网格，需要保留周界重划或改尺寸 | [已有壳网格重划](references/workflows.md#已有壳网格重划)，按周界要求选择模式。 |
| 结构化六面体、MapBlock、孔环或多块扫掠 | [结构化体网格](references/workflows.md#结构化体网格)，复杂件加载 `complex-hex-meshing`。 |
| 分块完成后验证网格流、端盖及公共面 | 按[首验范围规则](../complex-hex-meshing/SKILL.md#确定首验问题和最小关联块组)在 ANSA 用正式目标尺寸验证单块或最小关联块组。 |
| 明确要求普通体网格或四面体 | [指定类型的体网格](references/workflows.md#指定类型的体网格)，核对实体状态和公开生成器。 |
| 查坏单元、定位、优化或复验 | [网格质量](references/workflows.md#网格质量)，先明确检查范围及准则来源，按需定位，再按已授权范围修复。 |

## 执行和交付

- 根据当前工具契约准备范围、计划、备份和参数。工具范围不足时，记录具体缺口，先核对同版本原生能力，再使用已有授权内可回读的操作。用户要求的工程边界、单元类型和检查准则随任务传递。
- 写后独立回读实际模型状态、范围及关键结果。结果不确定时先查原 `operation_id` 或 `task_id` 和当前模型，再决定下一步。组合任务只在所依赖的阶段验收通过后继续。
- 先读任务回执的 `status`、`data.result` 和 `error`，批量结果逐项判断。终态成功时直接核对结果。待定或失败时查看 `recovery.action`，核实 `next_call` 与原目标和任务一致后执行只读核对，不重放原操作。
- `wait_original` 在总预算内等待。首次遇到 `unknown` 时用原 task_id 或 operation_id 和 `wait_ms=0` 核对一次。若返回 `stop_and_verify`，停止轮询和提交，检查执行记录及实际模型。写入失败先核实影响，再决定是否需要重新规划。模型或实体失效时重新取证，不能把旧 ID 直接套到新模型。
- 报告选中的工作流、实际结果、证据以及未完成项。缺少所需原生视图或 FE 画布证据时明确标为 `incomplete`。复杂实体续划同时给出块组计划、验收记录和可用检查点。
