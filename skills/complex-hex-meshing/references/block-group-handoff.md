# 块组计划与验收记录

在项目工作区按块组、阶段和修订号存放 `plan.yaml` 与 `acceptance.yaml`。在 ANSA 中实施前写计划，回读后写验收记录。下一阶段及相邻块组通过记录找到模型检查点、公共面和原始证据。两份文件由工作流维护，MCP 接收的是按当前工具契约和模型状态解析出的具体调用参数。

填写完成的参考样例见 [i10 块组计划](examples/i10-bore-map-handoff/plan.yaml) 和 [i10 验收记录](examples/i10-bore-map-handoff/acceptance.yaml)。两份文件根据历史试验回填，范围是同一次装配填充中的上部孔座 V3、V4 及其六张接口。i03 的试验作为接口匹配仍需验收质量的先例。样例中的 `runtime/` 路径相对于项目根目录，指向本机原始模型和回执。异地接续时随工作记录移交所需证据，并重新绑定模型与实际实体。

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

只有该阶段的必要检查已通过、且已保存所需的可复用检查点时，才记为 `passed`。部分结果或未知项保留 `incomplete`，发现不满足判据的项记为 `failed`。填充成功回执、质量单项通过和整件完成各自保留对应的证据与范围。

[复杂分块评审](partition-review.md)在 `partition` 阶段的 `evidence.reports` 引用分块图、候选 STEP 及其 SHA-256、试切与导出回读报告。在 `checks` 记录对应修订的用户确认范围及结论，待确认时保留 `incomplete`。ANSA 的端盖、映射和网格品质按后续阶段各自回读。

[Gmsh 试划](gmsh-trial.md)的 STEP 指纹、试划范围、分段、单元类型、连接及质量报告放入 `evidence.reports`，在 `checks` 记录试划结论。`checkpoint` 和 `interfaces` 的 `prepared`／`matched` 继续依据同范围 ANSA 的回读。

## 如何决定能否接续

1. **切分交面网格。** 确认分块范围、几何完整性和公共面邻接可用。把模型检查点和公共面的几何定位作为下阶段输入。
2. **面网格交填充。** 回读端盖角色、边链分段、面片拓扑和冻结状态。把已确认足以接续的公共面记为 `prepared`。对侧实体未生成时，仅记录已准备这一侧的证据。
3. **填充交相邻块组。** 对两侧均已填充且要求共形的面，核对完整的两侧单元面和节点连接后再记为 `matched`。填充的质量结论按实际单元、范围与项目准则记录。相邻块组可以引用 `prepared` 的公共面开始施工，随后核对双侧 `matched`。
4. **继续任务。** 读取前序记录的通过结论与接口状态，定位实际检查点。核对文件内容、重新取得当前模型绑定并回读将复用的范围和公共面。当前模型已有其他改动时，确认依赖的几何、接口、网格和判据证据仍适用。发现失配时，找出受影响的块组，更新计划并重新验证相关项。
