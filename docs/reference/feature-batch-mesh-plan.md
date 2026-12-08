# Features 与原生 Batch Mesh 接入方案

更新：2026-11-27。用户提出基于已有 Feature 识别增加 ANSA Batch Mesh，并为各个 Feature 配置网格规则。本方案承接[架构与执行约束](../architecture.md)。工作源码已接入命名 Session 创建与 Part 分配、既有 Session 参数、单 Round 孔与限定 FILLET 的 Treatment 提交及单 Session 执行。当前范围见[Batch Mesh 契约](batch-mesh.md)。显式场景树编辑、倒角实例、完整实例参数读取仍待核查。

## 可行性与范围

可以复用当前 `ansa_model_features_recognize`，开放 ANSA 自带的特征规则与批量网格功能。已有圆孔 `HOLE 2D`、圆角 `FILLET` 和倒角 `CHAMFER` 的身份、范围与只读关联可作为接入基础；无需先补完全部 Feature 类型、一般孔轴/厚度/距离算法或 Macro Join/Release。

需要区分三层对象：

| 层次 | 原生含义 | MCP 应提供的控制 |
| --- | --- | --- |
| Batch Session／Scenario | 指定 Part/Group/Property 等输入，承载 Mesh Parameters、Quality Criteria并执行批处理 | 创建/查询、明确输入范围、参数与文件读写、执行及统计回读 |
| 类型与过滤规则 | 在会话的 Features 设置中，按类别、尺寸等过滤条件选择 Treatment | 查询/设置有序规则、启用状态、默认规则与共享Treatment引用；保留原生匹配语义 |
| 单个 Feature 的 Mesh Treatment | 对已识别的具体Feature配置特殊处理 | 按模型、Part、类型+ID查询与绑定Treatment，回读生效值及引用关系 |

**一个 Feature 不等于一个 Batch Session。** 类型规则可以覆盖一组Feature，单Feature规则用于特定对象的覆盖。Batch执行通常以Part等范围组织，不能把“只给一个Feature改规则”描述成“执行时只改变这个Feature”。实际网格、周界及邻域影响必须按执行范围说明。

## 本轮核实的原生依据

本机环境为 ANSA 2026.1.0。用户手册确认：

- Features 支持为每个Feature设置独立Mesh Treatment，并在数据库中保存Features。
- 单Feature的特定规则优先于其他规则；Batch Mesh在Mesh Parameters的Basic设置中使用 **Existing Features = Keep** 时会尊重这些规则。
- Keep对已有Features的Part保留识别结果；**未识别Part仍可能按会话参数自动识别**。因此“Keep”不能直接宣称全程不会识别；首版应限定已识别且状态可读的输入Part，并核对运行前后Features。
- 会话类型规则可有多个过滤条件，条件同时满足才匹配；规则有顺序、启用状态及末尾Default规则。
- 对HOLE 2D，冲突规则优先采用靠前规则，不冲突的节点数和Zones规则可以同时生效。不得将所有类别简化为统一“只取第一个匹配规则”；其他类别逐项核对。
- 多条规则可能引用同一个Treatment；编辑共享Treatment会影响所有引用规则。更新前应展示引用范围，区分修改共享定义与复制后重新绑定。

来源：[本机Features手册](C:/Users/huang/AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0/docs/user_manual/features/features.html#mesh-treatment)、[本机Batch Mesh手册](C:/Users/huang/AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0/docs/user_manual/mesh/batch_mesh/batch_mesh.html)。上述是原生功能语义，尚不能替代MCP及Python逐项运行验证。

通过 `ansa-python-api` 技能静态核对，Batch Mesh目录及本轮精确查询均来自2026.1.0，缓存命中、索引完整、精确查询无歧义且源码未截断。候选接口如下：

| 操作 | 已找到的原生API | 仍需验证 |
| --- | --- | --- |
| 建立和查询任务对象 | `GetNewSession`、`GetNewMeshingScenario`、`AddSessionToMeshingScenario`、`GetSessionsFromMeshingScenario` | 当前实体类型/卡片、包含关系、名称与保存重开 |
| 绑定与读取模型范围 | `AddPartToSession`、`AddPartToMeshingScenario`、`GetPartsFromSession` | 对象类型、重复分配/跨会话归属及真实输入范围 |
| 规则参数读写 | `GetSessionParameters`、`SetSessionParameters` | 类型规则列表的完整序列化、引用ID、顺序、增删和默认规则保护 |
| 参数文件交换 | `Read/SaveSessionMeshParams`、`Read/SaveSessionQualityCriteria` | 版本、文件格式、导入后的实际参数与规则回读；不以文件名作为设置成功依据 |
| 执行与统计 | `RunSession`、`RunMeshingScenario`、`WriteStatistics` | 终态、失败对象、第二次尝试、时间限制与实际FE变化 |
| 单Feature规则创建/绑定 | 原生GUI功能已确认；`FeatureHandler.apply_treatment`在历史运行时调查中存在 | 规则本体的读取/创建/绑定API、可写卡片和持久性尚未建立可靠契约；执行方法存在不等于能创建规则 |

`GetSessionParameters`可返回字符串或字符串列表。`SetSessionParameters`使用defaults格式的字段和值，**返回0成功、1失败**；不能套用其他API的布尔成功逻辑。`RunSession`返回1仅表示已经运行，0为未激活、2为未运行、-1为时间限制或Pause-Break中止；`ret_ents`还可给出第二次尝试的面ID，不等于所有质量项通过。

当前安装附带的 `Automotive_Parameters.ansa_mpar` 提供可核对的序列化样例：`bm_features_handling=Keep`，以及 `rule_hole_2d/treatment_hole_2d`、`rule_fillet/treatment_fillet`、`rule_chamfer/treatment_chamfer`。规则与Treatment通过引用编号关联，同一关键字可出现多次。**它是CFD模板，仅用于确认字段与文件结构，不照搬其网格类型、数值、默认策略或阈值。** 这些字段能否通过当前会话API正确写入、回读和执行，须在独立夹具核实。

本机API文档入口：[batchmesh](C:/Users/huang/AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0/docs/extending/python_api/html/reference/api_ref_ansa/generated/ansa.batchmesh.html)。历史Treatment探针不构成现有正式接口，现有支持范围仍见[Features契约](model-features.md)。

## 首批支持目标

首批先接入已有类别，逐类开放真实可控参数：

| Feature | 可配置的原生规则方向 | 首批边界 |
| --- | --- | --- |
| HOLE 2D／Round | 按直径/形状过滤，孔周节点数、节点分布、Zones数量与宽度 | 先验证节点数，再验证Zone；不默认填孔、改变孔径或创建连接 |
| FILLET | 按半径/宽度/角度等过滤，单元行数、局部长度 | 先验证行数或长度；不默认sharpen/split等去特征处理 |
| CHAMFER | 按宽度/角度过滤；原生手册列出sharpen、split或off | 先读取、保留和关闭处理；几何简化作为显式独立变体验证，不承诺与圆角相同的行数控制 |

识别阈值与网格处理参数分别表达；对已经识别的目标可配置Treatment而不重新识别。未支持的Feature类型、字段或Treatment应明确拒绝，不静默忽略。参数来自调用方或明确选择的原生配置文件；不自动推导工程尺寸、载荷、疲劳要求或质量阈值。

## 接口设计方向

以下是职责分组，尚未固定公开工具名或注册数量。实现时先核对已有schema及通用实体/模型接口，按语义复用。

1. **读取与预览。** 读取Session/Scenario、输入成员、Mesh Parameters、Quality Criteria、类型规则、Treatment引用及来源；已有Features清单可扩展返回单Feature规则。无法读到实例规则时标记未知，不用Part的Treatment字段代替。
2. **配置与绑定。** 显式创建/编辑Session、分配Part，导入或设置经核对的规则。修改单Feature规则与修改会话类型规则分开表示；若Treatment被共享，展示影响范围。配置操作不隐式生成网格。
3. **执行。** 指定一个Session或Scenario运行；首版不提供“运行所有场景”的隐式默认。复用持久任务、原操作查询、备份、范围与设置恢复，返回原生状态和实际统计。
4. **导出与回读。** 保存/读取参数和准则文件，回读规则与模型修改的持久性；网格效果、规则持久性和工程质量分别报告。

规则预览可以列出可证明的候选匹配及缺失字段，不能自行复制ANSA的全部规则引擎、把推测写成真实命中，或将缺少来源的计算当作原生运行统计。复杂的优先级和不冲突规则组合以原生执行为准，并通过限定例验证。

## 实施顺序与停止条件

| 批次 | 内容与最小产出 | 通过条件 |
| --- | --- | --- |
| B0：原生契约核查 | 从既有Features选一组标准圆孔；核对Session读写、规则列表与单FeatureTreatment读法；保留官方参数依据和最小夹具 | 能区分会话规则与实例规则，确认参数持久化方式；未确认实例绑定API时单列缺口，不伪造可用入口 |
| B1：会话与类型规则 | 一个显式Part／Session，基础尺寸与单元类型、Existing Features=Keep、明确已有网格策略、HOLE 2D节点规则、质量准则输入及执行/统计 | 规则写入后可读回、目标Features保持、实际孔边离散符合所选原生模式，组外保护与必要保存重开通过 |
| B2：单Feature独立规则 | 核实创建/绑定/编辑/清除的原生方法；给两个同类Feature分别配置规则，验证实例覆盖及共享引用 | 不同Feature绑定不同Treatment，Batch尊重实例规则；配置修改与模型效果可独立回读。此项通过后才声称支持“逐个Feature设置规则” |
| B3：类别与组合扩展 | 先FILLET行数/长度，再CHAMFER显式处理变体；规则顺序/共享引用风险和可复用文件 | 按变更需要增加最小用例；不为凑齐全部类别枚举组合，不开展复杂零件自动规划 |

B0可并行核对会话规则与实例规则。B1可独立交付，但其能力名称必须是“按类型/过滤条件配置Batch规则”，不能冒充B2已完成；若用户任务只要求实例级规则，B2的未知项就是该任务的明确未完成部分。

`apply_treatment`不作为Batch规则配置的共同前置条件：Batch本身可以执行已配置规则。若另外开放“立即对指定Feature应用Treatment”，需单独确认签名、前置网格、影响范围和返回语义。某一路径失败时保留原操作信息并回读，不换键重放，不无边界枚举参数试错。

## 最小验证与保护

- 新配置必须可读回：规则顺序、启用状态、过滤条件、Treatment参数和共享引用均有依据；持久化核验在实际修改后的数据库进行。
- 用两个同类Feature的有限夹具区分默认规则和特定规则。节点数须按原生“整孔/圆弧段”等分布模式核验，不机械等同于简单模型的总节点数；单元行数也按声明局部范围核对。
- 明确Existing Mesh的Erase/Improve/Freeze、周界处理、去特征及方向设置，不能沿用模板中的破坏性设置而不披露。临时全局设置恢复不等于模型回滚。
- 已识别范围、实例/模型身份、备份、冻结/工程引用和组外范围沿用项目保护；Batch可能影响整个输入Part，不能把保护范围缩成单Feature成员。
- 运行返回码、原生统计、实际网格与质量报告分别验收；原生time_limit和MCP等待超时含义不同，未知结果先查询原任务。
- 离线、模拟、原生按本批真实证据缺口选择，不全量回归。功能验收通过即结束该批，不以工业模型工程质量或完整几何分析作为门槛。

## 当前结论与未完成项

2026-11-17 已接入 Session 成对规则参数读写、单 Round 孔规则提交和单 Session 执行。2026-11-18 已接入命名 Session 创建与 Part 分配，验证了 Round 孔规则覆盖与限定圆角固定行数。完整实例读取的 Python API 仍待查明。Batch 执行使用显式拓扑策略并回读实际变化。Macro Join/Release 单独排期。证据见[验收记录](../acceptance.md)。 单圆孔覆盖清除已于 2026-11-27 通过原生验收。

已有 Session 的归属可在整 Part 初划期间保留。基础整 Part 初划使用 `ansa_batchmesh_shell`，执行已配置 Session 使用 `ansa_batchmesh_run`。 [Batch Mesh 入口](batch-mesh.md#整-part-初始壳网格)

2026-11-26 的壳 Batch Session 扩展先验收圆孔分档和圆角固定行数，随后通过第二批二维翻边宽度筛选及固定行数／目标尺寸、第三批倒角 `off` 及平顶冲压固定行数、第四批锐边间距／Freeze 及边带。尾缘和三维孔按专项需求排期，锐化、切分、冲压移除及 DM 表示应用按独立几何操作验收。入口见 [Batch Mesh 参数契约](batch-mesh.md#二维翻边按宽度配置)，有限夹具证据见 [第二至第四批验收](../acceptance.md#2026-11-26-二维翻边倒角冲压与特殊周界)。

2026-11-27 独立接入倒角 `sharpen` 与 `split`。两项操作分别提供 Session 默认配置、计划候选面和显式执行许可。复用同一 ABAQUS 倒角夹具对照 `off`、`sharpen`、`split`，分别核对 CAD 变化、实际网格连接、组外保护及保存重开。切分后的 CAD 面可共用一个网格 Macro。见 [倒角锐化契约](batch-mesh.md#倒角锐化)、[倒角切分契约](batch-mesh.md#倒角切分) 和 [切分真机验收](../acceptance.md#2026-11-27-倒角-split)。

2026-11-27 接入已识别三维直圆通孔的孔径分档、周向节点数和孔口环带。独立 ABAQUS 夹具核对两档命中、Default 回退、上下孔口和孔壁的共边，以及保存重开。沿环带切面、填孔和盲孔仍按专项需求排期。[三维孔契约](batch-mesh.md#三维通孔按孔径分档)

2026-11-27 扩展原生三维通孔分档，开放两端首次命中同一档的锥通孔，并验收由 ANSA 识别为两个等径特征的台阶通孔。两类孔均通过公开 MCP 运行，实测两端孔口、环带、孔壁共边和保存重开。[锥孔与台阶孔验收](../acceptance.md#2026-11-27-三维锥孔与台阶通孔)

2026-11-27 通过 `ansa_feature_treatment` 接入单圆孔实例覆盖清除。NASTRAN 双孔夹具确认目标孔回到 Session 默认、另一孔仍用原覆盖，并验证保存重开。[验收记录](../acceptance.md#2026-11-27-单圆孔-treatment-清除)

ANSA 2026.1.0 的 Python 接口尚未找到可直接读回实例规则或确认其绑定状态的入口。双孔已有壳网格探针验证了 `FeatureHandler.apply_treatment([feature])` 能改变目标孔周节点数，但同一板远离孔口的壳网格也有变化。已有网格的局部应用继续以可证明的作用范围、邻区连接和保存重开为开放条件。[原生探针结果](../acceptance.md#2026-11-27-单圆孔-treatment-实例读取与局部应用探针)
