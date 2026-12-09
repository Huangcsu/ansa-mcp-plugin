---
name: ansa-best-practices
description: >-
  ANSA 有限元前处理的统一工作流入口。用户只描述需求时，依据预期结果、模型现状和可用 MCP 工具选择工作流。适用于查看模型、几何检查与清理、干净 STEP 的 CadQuery/OpenCascade 切分、特征处理、壳网格初划与重划、结构化六面体与扫掠、体网格及网格质量检查和修复。也适用于组合任务、续做任务以及不知道该用哪个 ANSA Skill 或工具时。ANSA preprocessing workflow router for STEP partition, geometry cleanup, shell meshing, structured hexahedral meshing, and mesh quality.
---

# ANSA 前处理工作流导览

从用户要交付的结果选工作流。用当前模型和工具契约确认适用性后，直接执行已授权且具备前提的步骤。多个目标按工程依赖串联，每步回读结果后再进入下一步。

## 先确定目标和起始状态

1. 判断任务要查看、出方案、试做、修改模型还是继续已有任务。识别最终交付是清理后的 CAD、面网格、结构化实体网格、指定类型的普通体网格，还是检查报告。用户提到 Map、扫掠、全六面体、公共面或块组时，按最终结构化目标组织整个流程，面网格是其中一个阶段。
2. 有 ANSA MCP 时，从实际工具清单识别可用操作，使用当前公开的工具名和 schema。优先用 `ansa_connection_status` 和 `ansa_model_snapshot` 核对连接目标、模型和 deck，再按任务读取单位、Part、FACE 和网格状态。名称、尺寸和位置用于定位实体。续做时先核对已有检查点及待接续范围。
3. 用户只要求检查或方案时，保留只读范围。只有截图、CAD 描述或只读工具时，给出能验证的结论和后续操作方案。关键范围或工程要求无法从模型与上下文确定时，只询问会改变结果的那一项。已授权的常规操作在工具前提满足后继续执行。

## 确认 MCP 的 Python 环境

- 已连接 ANSA MCP 时，直接调用当前宿主公开的工具。外部 MCP 的 Python 由该服务配置的 `command` 决定。
- 安装、重新配置或运行依赖本项目包的本地诊断时，用该安装的解释器绝对路径。源码安装使用 `<源码根目录>/.venv/Scripts/python.exe`，发行安装使用 `mcp-config.json` 里的 `command`。用同一解释器安装并检查依赖。ANSA 原生脚本由 ANSA 自身的 Python 执行，外部 STEP 工具按需使用 `--cad-python` 指定的 CAD 环境。见[安装说明](../../docs/installation.md#源码开发安装)。

## 结构化六面体先确定处理范围

1. 规划复杂实体切分时，先做只读几何对称性预检。对干净的单实体 STEP，从 `ansa_cad_partition` 的实际 schema 选择对称性操作。对已加载模型，用当前几何、截面和相邻关系核对候选变换。
2. 在第一刀前记录镜面或轴线、周期角、容差、变换后的几何对应和待查项。确认后比较整件与代表域，并标出接缝。证据不足时按整件规划。几何对应和半模型求解所需的工程条件分别核对。
3. 加载 [complex-hex-meshing](../complex-hex-meshing/SKILL.md)，先用最小关联块组核对端盖、公共面和分段，再按证据扩展。续划时从已有检查点读回当前网格和接缝。

## 选择工作流

| 用户目标和模型状态 | 工作流 |
| --- | --- |
| 看模型、找面、识别孔或检查几何 | [几何诊断与清理](references/workflows.md#几何诊断与清理)，先读并定位。 |
| 看复杂件实际画面，或在干净单 solid STEP 上比较候选切面、真试切并导出分块 STEP | 加载 [ansa-view-and-partition](../ansa-view-and-partition/SKILL.md)，文件级切分使用 `ansa_cad_partition`。 |
| 复杂交界首次分块，或调整影响相邻块的切面、公共面和扫掠路径 | 按[复杂分块方案评审](../complex-hex-meshing/references/partition-review.md)交付实际试切图，经确认再试划。 |
| 已绑定 ANSA 模型、已有验收 FE、冻结公共面或局部返工 | 加载 [ansa-view-and-partition](../ansa-view-and-partition/SKILL.md)，沿用现有 ANSA 范围保护、切分、MapBlock 和 rework 操作。 |
| 清除明确的多余面、简化小孔或做指定切分 | [几何诊断与清理](references/workflows.md#几何诊断与清理)，按缺陷和保护范围选择原生操作。 |
| 给尚无 FE 的 Part 第一次划常规面网格 | [壳网格初划](references/workflows.md#壳网格初划)，优先原生 Batch Mesh。 |
| 配置圆孔节点、Washer、圆角行数或倒角处理 | [Feature 与 Batch Session](references/workflows.md#feature-与-batch-session)，按 Session 规则或受支持的实例覆盖处理。 |
| 已有面网格，需要保留周界重划或改尺寸 | [已有壳网格重划](references/workflows.md#已有壳网格重划)，按周界要求选择模式。 |
| 结构化六面体、MapBlock、孔环或多块扫掠 | [结构化体网格](references/workflows.md#结构化体网格)，复杂件加载 `complex-hex-meshing`。 |
| 比较已分块 STEP 的结构化试划或边分段方案 | 由 [complex-hex-meshing](../complex-hex-meshing/SKILL.md#可选的-gmsh-试划)选择独立 Gmsh 试划，明确方案可直接在 ANSA 验证。 |
| 明确要求普通体网格或四面体 | [指定类型的体网格](references/workflows.md#指定类型的体网格)，核对实体状态和公开生成器。 |
| 查坏单元、定位、优化或复验 | [网格质量](references/workflows.md#网格质量)，先报告并定位，再按已授权范围修复。 |

## 执行和交付

- 根据当前工具契约准备范围、计划、备份和参数。工具范围不足时，记录具体缺口，先核对同版本原生能力，再使用已有授权内可回读的操作。用户要求的工程边界、单元类型和检查准则随任务传递。
- 写后独立回读实际模型状态、范围及关键结果。结果不确定时先查原 `operation_id` 或 `task_id` 和当前模型，再决定下一步。组合任务只在所依赖的阶段验收通过后继续。
- 先读任务回执的 `status` 和 `data.result`。回执已含终态结果时直接使用；任务仍待执行或结果未知时，按回执中的原任务 ID 查询。
- 报告选中的工作流、实际结果、证据以及未完成项。复杂实体续划同时给出块组计划、验收记录和可用检查点。

## STEP 文件级切分

- 干净单实体 STEP 使用 `ansa_cad_partition` 试切。由 Agent 比较候选，选定后用预览指纹导出新的 STEP。按[几何切分与 ANSA 实景取证](../ansa-view-and-partition/SKILL.md)配置外部 CadQuery/OpenCascade，并在隔离的 ANSA 模型中核对公共面、端盖和网格。
- 涉及已验收 FE、冻结接口或当前模型局部返工时，按现有 ANSA 受保护的范围操作。
