# 开发说明

本页介绍开发环境、源码边界和验证方式。工具参数与支持范围见[工具参考](tools.md)，模型操作约束见[架构说明](architecture.md)，历史验收结果见[验证范围](acceptance.md)。

## 开发目标与需求入口

将教学笔记或关键帧制作成独立网格案例时，按[网格案例深度重建 Skill](../skills/mesh-case-reconstruction/SKILL.md)逐例取证、建模、出图和入库。用户查阅现有案例只需[网格工程案例库](../skills/mesh-case-library/SKILL.md)。

**将 ANSA 原生能力以清晰、可组合、可验证的 MCP 接口开放给大模型。** 开发按“原生操作需求 → 已有接口与原生能力核对 → 最小工具契约 → 限定操作验证 → 可用交付”推进。后续顺序、首批 Macro Join/Release 设计及旧路线迁移见[开发路线](roadmap.md)。

需求来自用户操作、原生功能及实际调用缺口。先核对现有 action、参数和结果能否表达需求，再新增接口；脚本长尾能力与专用工具契约分开记录。工程规则、分块方案、网格尺寸与单元选择由 Agent／工作流根据工程输入制定。

原生 API 已有的高层自动化可以薄封装；自定义算法须明确原生缺口、复用价值及维护边界。当前解析几何等已有能力继续按原契约维护，不能仅因路线调整删除、改语义或放宽门禁。

## 环境

开发使用 Windows 和 64 位 CPython 3.12；真实 API 验证需要有效授权的 ANSA 2026.1.0 GUI。在仓库根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements-runtime.lock
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

运行依赖由 `pyproject.toml` 声明，Windows/Python 3.12 的精确版本集在 `packaging/requirements-runtime.lock`；开发依赖补充构建和测试所需的包。当前运行锁未包含下载哈希。

普通文档、源码及离线单测无需启动 ANSA。原生验收使用独立实例；官方帮助、SDK 和用于离线 CAD 检查的额外环境由开发者自行准备，不进入运行依赖或源码发布。

## 目录

| 位置 | 职责 |
| --- | --- |
| `src/ansa_mcp_plugin/mcp/` | MCP 参数、结果 schema 与工具入口 |
| `src/ansa_mcp_plugin/backend/` | 连接、目标绑定、持久任务和调度 |
| `src/ansa_mcp_bridge/operations/` | ANSA 主线程内的模型操作、保护与回读 |
| `src/ansa_mcp_bridge/ui/`、`platform/` | 原生面板、定时器、窗口和进程保护 |
| `src/ansa_mcp_shared/` | 协议、身份及操作分类，仅依赖标准库 |
| `scripts/`、`packaging/` | 安装、构建、依赖清单与原生插件入口 |
| `tests/unit/` | 离线行为回归及必要夹具 |
| `tests/integration/` | 模拟链路、独立原生验收和共用验收助手 |
| `tests/fixtures/` | 可公开、可复用的自制输入 |

原生验收共用的身份回读、绑定、超时及 RPC 助手在 `tests/integration/ansa_runtime_helpers.py`；现用执行骨架为 `stage_three_ansa.py`，模拟桥接由 `stage_two_simulated.py` 提供。纯校验助手可供单测和验收驱动共同使用，单测应直接加载助手，避免导入完整真机驱动。

正式运行源码放在 `src/`。一次性探针、专项恢复、临时分析工具、用户模型及原始报告保留在被忽略的本机档案中。

## 应用任务中的几何对称性

复杂几何方案中的对称性、代表域选择和网格验收按[复杂六面体网格 Skill](../skills/complex-hex-meshing/SKILL.md#确定处理范围)执行。开发及调用单项原生操作时，按该工具的实际输入范围和副作用验证前置条件。

## 原生能力优先

新增或修改几何、网格、检查和模型操作时，按以下顺序确定方案：

1. 核对当前版本 ANSA 的原生功能、Python API 和已有 MCP 工具，确认签名、参数、返回值、deck 及实体字段。文档缺项或函数名称不能直接证明能力有无。
2. 原生能力可用时直接调用或做薄封装，复用任务、范围、备份、配置恢复和独立回读。
3. 文档与运行时行为不一致时，使用独立最小夹具验证；API、序列化和配置问题先在离线环境解决。
4. 确认原生能力及已有实现不能满足需求后，先判断缺口属于必要接口适配、可独立复用的派生能力，还是工程应用策略。只有前两类且价值与范围明确时才增加自定义算法或外部依赖；工程策略放在 Agent／工作流中。

ANSA API、GUI 和模型探测均在所属 ANSA 主线程执行，通信线程只校验、收发和排队。看似只读的原生集合查询也可能实例化节点，须先核对实际副作用。实体卡片读取先查 `card_fields`，再显式读取字段；缺失值不能当作零。

网格生成复用原生算法，参数规划、拓扑审计和回读负责界定输入与验证实际结果。原生派生的面积、重心或质量汇总发生变化时，先确认其物理含义与重算证据；允许的显示或舍入差异须有明确字段范围，不能扩展到坐标、连接、材料或工程定义。

测量、识别、显示及设置分别标注模型/会话副作用。原生测量需要创建实体时可设计显式写接口，不隐藏在只读工具内，也不以“必须无副作用”为理由默认另造几何算法。参数区分原生默认、GUI设置和插件默认；实际影响、原生返回语义和独立回读一并核对。

## 求解器无关的几何与网格核心

Geometry、Surface Mesh 和 Volume Mesh 的通用流程按几何范围、网格类型、算法和参数定义，共用 ANSA 原生操作。调用方从当前模型绑定取得 deck，用户无需为通用网格流程另选求解器。本阶段一般写入及 FE 卡片适配覆盖 NASTRAN、ABAQUS、LS-DYNA，各工具的可用范围以契约为准。

- 几何身份、分块关系、整数边分段、源／目标／侧壁对应和格点拓扑可按一致的输入输出契约复用。
- 实体类型、卡片字段、属性与材料引用、单元公式和阶次、导入导出格式属于 deck 适配。
- 质量算法、阈值、时间步和分析要求按目标 deck 与项目准则核对，不随几何逻辑自动共用。
- 用代表性夹具验收三个功能域的共用流程。涉及具体 deck 的实体、属性或结果回读差异时，对受影响的适配做定向验证。
- 扩展 deck 时核实实际差异，不能通过删除执行门禁代替适配；分别记录 ANSA 原生能力、MCP 可调用能力和已验收范围。

共同模型基础与跨求解器互操作的产品背景见 [ANSA 产品资料](https://www.beta-cae.com/ansa.htm)、[Cadence ANSA 产品页](https://www.cadence.com/en_US/home/tools/engineering-simulation/ansa-preprocessor.html)及[官方手册概览](https://www.beta-cae.com/brochure/ansa_brochure.pdf)。各工具当前支持范围仍以仓库契约为准。

## 新增或修改工具

开始前明确目标、修改范围、最小验收和停止条件，检查 Git 状态并保留已有改动。工具变更同时检查：

- 当前原生版本与文档依据、已有操作入口、输入对象和单位、必要副作用、结果与后续工具的衔接。
- MCP 参数和结果 schema。
- `ansa_mcp_shared/operations.py` 中的读写、模型变更和 deck 分类。
- 桥接分派、执行前门禁、备份、配置恢复、失败回读及原操作幂等。
- `scripts/stage_native_release.py` 的显式源码清单。
- [工具参考](tools.md)及对应专项契约。

几何及网格操作的输入边界分别见[结构化网格](reference/structured-meshing.md)、[关联范围与冻结](reference/mesh-scope.md)、[已有边界编辑](reference/perimeter-edit.md)、[已有面网格重划](reference/surface-remesh.md)和[质量工作流](reference/mesh-quality.md)。使用案例用于发现缺口和限定验证，通用工具中不写死案例编号、尺寸或分块方案。

验收分别报告接口行为、原生操作效果、组合调用、工程应用和安装状态。新增操作按实际副作用选择必要保护和回读；不把一般厚度、完整特征解析或项目工程质量变成所有工具的统一前置条件。已有保护的调整须单独解释风险与验证依据，不能借目标收敛直接删除。

## 最小验证

**默认只执行与本次改动直接相关的最小测试集。** 执行前简述要验证的行为、所选检查和通过条件。

- 优先复用已有用例和夹具，从具体测试方法开始，必要时才扩大到测试类或模块。缺陷修复仅补缺失的最小复现，新功能仅补主路径和确有风险的失败分支；不穷举参数或重复实现细节。
- 按证据缺口选择验证层。离线测试用于 schema、参数和状态行为；模拟 MCP 用于通信和持久任务；原生小夹具用于真实 API 效果。无需每次逐层跑齐或重复相同断言。
- 只有用户要求、共享契约影响、实际失败或可定位的未解风险，才扩大范围并说明原因。默认不运行全目录回归、跨 deck、压力或工业模型验收。
- 最小验收通过即停止。仅在相关实现、依赖、运行条件变化或新证据使原结果失效时，重跑受影响检查；失败先定位，再定向复验。
- 纯文档、注释和不改变行为的低影响修改只检查内容、链接及差异格式，不新增自动化测试，不运行模拟或原生验收。模型写入所需的目标、范围、备份和独立回读始终保留。

定向单测命令模板：

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -B -X utf8 -m unittest 'tests.unit.<模块名>.<测试类名>.<测试方法名>' -q
git diff --check -- <本次修改的文件路径>
```

## 模拟与原生验收入口

以下为按需选用的入口，不构成每次开发的必跑清单。模拟检查也使用全新的用户私有运行目录：

```powershell
$smokeHome = Join-Path $env:USERPROFILE ('ANSA-MCP-Plugin-Runtime\smoke-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -B -X utf8 tests/integration/simulated_mcp.py --runtime-home $smokeHome
```

多客户端竞争与共享后端分别使用 `duplicate_client_mcp.py`、`shared_backend_mcp.py`；各自使用新的 `--runtime-home`，按对应生命周期模式核对。模拟模型效果不能替代 ANSA 原生验收。

| 入口或分组 | 用途 |
| --- | --- |
| `stage_three_ansa.py` | 准备、绑定与核验独立 ANSA 实例 |
| `geometry_features_ansa.py`、`geometry_boundary_ansa.py` | 几何特征、辅助边界与独立回读 |
| `cons_seed_ansa.py` | 原始边界整数分段 |
| `cad_map_ansa.py`、`map_block_prepare_ansa.py`、`map_block_fill_ansa.py` | 有限 CAD Map、MapBlock 准备与填充 |
| `annular_freeze_mcp_ansa.py`、`annular_map_fill_ansa.py` | 有限孔环的源面、冻结与填充 |
| `mesh_scope_ansa.py`、`perimeter_edit_ansa.py`、`surface_remesh_ansa.py` | 关联范围、冻结、边界编辑与已有面网格重划 |
| `quality_workflow_ansa.py`、`quality_templates_ansa.py`、`quality_mcp_ansa.py`、`quality_large_ansa.py` | 原生质量、模板、公开 MCP 及分页报告 |
| `stage_three_ribbon_lifecycle.py` | 所属窗口的原生面板生命周期 |
| `stage_four_external_install.py`、`stage_four_native_install.py` | 独立安装产物的外部服务与原生入口 |
| `cad_domain_offline.py`、`annular_boundary_offline.py` | 离线 CAD 清单和孔环边界审计 |

从 `tests/integration/` 调用入口前，阅读其 `--help` 和输入要求。部分入口使用已准备的实例及指定检查点，不能把旧报告目录作为新验收覆盖，也不能将整段入口作为失败重试器。离线 CAD 清单审计所需 Gmsh 使用独立 Python 环境，不安装到 ANSA 或正式运行环境。

CAD Map 明确传入已有相容边界网格的隔离模型绝对路径。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/integration/cad_map_ansa.py "<owned-run-dir>" --input "<已有边界网格的盒体.ansa绝对路径>"
```

普通及恢复运行也需 `--input`；只读 `--finalize-persistence` 不接受该参数。路径在连接和模型任务前校验，报告记录来源。几何、实体编号和属性等有限夹具前提仍需按脚本契约准备。

`mapped_surface_ansa.py` 使用新入口 `ansa_mesh_mapped_surface` 验证独立 i10 夹具。旧首次划分夹具 `stage_three_mesh_ansa.py`（初次运行）、`stage_three_mechanism_mesh_ansa.py`、`structured_boundary_ansa.py`（生成网格）、`annular_sweep_ansa.py` 和 `cad_map_ansa.py --from-cad` 的复现需要原验收版本的 `ansa_mesh_surface` schema。已有任务查询及独立保存证据仍按原恢复流程读取。

孔环扫掠在保存前和重开后保留完整快照及原生 Part 重算证据，仅在现有持久性核验通过后设置完成状态。原始差异单独记录；已有派生量舍入规则不放宽节点、连接、CAD 或材料的保护。

原生验收执行前核对唯一 translator、PID、进程启动时间、完整参数、会话和模型上下文；仅写入已确认归属的独立模型。失败或超时后先查询原任务与执行记录。报告分别说明离线、模拟 MCP、真机回读、保存重开及所属窗口画布的证据范围。

## 运行配置

ANSA 进程可通过 `ANSA_MCP_SCOPE_EVIDENCE_MAX_BYTES` 调整完整 scope 快照编码预算：默认 16 MiB，允许 256 KiB 至 64 MiB 的整数字节数，非法值在读取模型前拒绝。它不改变显式专项预算、10000 实体范围上限或 1 MiB TCP 帧上限；完整证据仍通过摘要、分页或文件使用。

例如，在启动 ANSA 前的 PowerShell 环境中设置：

```powershell
$env:ANSA_MCP_SCOPE_EVIDENCE_MAX_BYTES = [string](64 * 1MB)
```

## 文档与发行维护

[工具参考](tools.md)维护能力入口与契约链接；实际 schema 由服务提供。迁移映射保存在 `docs/tool-mapping.json` 和 `docs/reference/legacy-mapping.md`，修改映射后运行 `scripts/update_tool_mapping.py`。版本变化写入[更新记录](../CHANGELOG.md)，验收条件、结果和未覆盖范围写入[验证范围](acceptance.md)，开发指南保留可持续使用的流程与规则。

功能提交包含正式源码、使用与维护文档、必要构建脚本及可复用测试。移动或归档文件前，核对静态导入、动态加载和文档引用；需要时提取最小共用助手，避免本机残留掩盖提交缺失的依赖。暂存使用明确路径，不将全部未跟踪文件自动纳入提交。

源码开发入口、外部 wheel、原生包构建和回退见[安装说明](installation.md)。正式源码、开发配置与运行控制数据分别管理，发布产物进入 Releases；构建与验收规则见[发布说明](releasing.md)。
