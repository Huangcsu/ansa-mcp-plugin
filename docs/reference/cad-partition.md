# CadQuery/OpenCascade 外部 STEP 分块

`ansa_cad_partition` 用于单实体 STEP 的几何对称性预检、试切与导出。分块时由 Agent 设计候选切面，CadQuery 构造几何，OCP 调用 OpenCascade `BOPAlgo_Splitter` 实际切分。MCP 返回闭合体块、体积、短边小面及公共面归属。原生 `ansa_geometry_partition_plan/apply` 适用于其契约内已加载到 ANSA 的 FACE 切分和局部处理。

## 配置

工具在 `full`、`geometry` 和 `volume-mesh` 组公开。用 `--cad-python <绝对路径>` 或 `ANSA_MCP_CAD_PYTHON` 指定已安装 CadQuery/OCP 的 Python。参数优先于环境变量，未配置时使用 MCP 自身的 Python。调用该工具时才启动 CAD 子进程，依赖缺失时返回 `CAD_KERNEL_UNAVAILABLE`。正式安装包无需包含第三方 CAD 库。若另外制作包含 OCCT 二进制的发行包，按实际发行文件核对 Apache 2.0、LGPL 2.1 及 OCCT 特别例外等许可。

所有路径在运行 MCP 前端的机器上解析，可从不同宿主调用同一 schema。无需绑定 ANSA。该工具的回执直接返回给调用方，使用文件是否存在与 SHA-256 核对已成功发布的产物。

## 对称性预检

分块前可调用 `action="symmetry"` 和单实体 STEP 的 `source_path`。默认过实体体积重心，从坐标轴和有限几何轴提出镜面及 180° 旋转候选。可以通过 `symmetry_candidates` 指定待核对的变换，用 `discover_symmetry=false` 只检查这些候选。镜面用 `kind="mirror"`、`origin`、`normal`；旋转用 `kind="rotation"`、`origin`、`axis`、`angle_deg`。坐标和 `linear_tolerance_mm` 使用毫米，`relative_volume_tolerance` 是相对体积容差。

预检在内核中比较原实体与变换后实体的双向差体积，体积差必须同时满足相对体积预算和表面积乘线性容差的预算。`tolerance_gate` 回报当前几何尺度及允许的线性容差上限。用 `data.candidates` 的逐项结论、候选来源和未核实项判断处理范围。自动候选覆盖有限，验证某个角度时可显式传入。工程材料、连接、载荷和边界条件，以及 ANSA 内的公共面和可映射性各自需要证据。`symmetry` 只返回检查结果。

## 试切和导出

需要准备候选切面时，可在同一 CadQuery/OCP 解释器运行 `python -m ansa_mcp_plugin.cad_partition_candidates <source.step>`。按[候选切面与接口规划](../../skills/complex-hex-meshing/references/sweep-and-interface-planning.md#生成并验证两类候选)选取输出中的独立 `cuts`，交给下方的 `preview` 真试切。

1. **`preview`** 传 `source_path`、`cuts` 和可选容差。工具在临时副本上执行真切分，原文件保持不变，返回实际结果与 `plan_sha256`。
2. **`export`** 重用相同 STEP、切面和容差，另传 `expected_plan_sha256` 与新 `output_path`。指纹绑定 STEP 字节、切面、容差、CAD 依赖版本和工作进程实现。指纹失配返回 `CAD_PLAN_MISMATCH`。写入在目标目录临时进行，采用共享拓扑 STEP 模式，独立重读通过后才发布新文件。已经存在的目标文件返回 `CAD_OUTPUT_EXISTS`。

```json
{
  "action": "preview",
  "source_path": "C:/work/part.step",
  "cuts": [
    {"kind": "plane", "origin": [0, 0, 5], "normal": [0, 0, 1]}
  ]
}
```

- `source_path` 和 `output_path` 为绝对 `.step`／`.stp` 路径，输出父目录须已存在。输入由一个有效正体积实体组成。
- `prepare_review` 默认为 `false`。只有 `export` 可设为 `true`。例如指定 `part.step` 时，在同一目录另写 `part.plan.yaml` 和 `part.export.json`。前者为 JSON 语法的 YAML 草稿，后者为完整结构化回执。该选项不参与试切指纹。草稿按 CAD 块号命名，多个面片属于同一块对时只生成一个接口号。
- 三个路径预先检查，任一被占用时拒绝导出。文件按 STEP、草稿、回执顺序逐个发布，不覆盖旧文件。遇到并发占用或发布失败时，已发布的 STEP 仍为 `exported`，查看 `warnings` 和 `artifacts`。只有同时取得 `partitioned_step`、`review_plan_draft`、`export_receipt` 才进入[评审交接](../../skills/ansa-partition-review/SKILL.md)。不完整时保留已有文件，用新文件名重新导出。
- `cuts` 接受 1–32 个切割工具，坐标用毫米。`plane` 传原点和非零法向。`sheet` 传按周界顺序排列的四个共面角点，用有限大小切片限制切割作用范围。各切面在同一次布尔分割中求交，回包报告整组切分结果。
- 布尔分割报告错误或警告时返回 `CAD_PARTITION_REJECTED`，消息包含本次切割工具数量和可读到的 OpenCascade 警报键，按错误和警告列出。警报针对整组切面。若要定位组合问题，可在同一源 STEP 和容差下比较通过的子组合与失败的整组，并保留两份回执。通过的子组合只能支持其自身的分块结论。
- `fuzzy_tolerance_mm` 为 OpenCascade 额外模糊容差，默认 `0`。`relative_volume_tolerance` 默认 `1e-6`，用于源体积守恒和 STEP 回读的相对数值比较。回读的体积误差按全部体块的绝对偏差之和计入整件预算，位置和包围盒比较按整体跨度换算长度公差。它们不定义网格质量要求。

## 回读和交接

- 试切核对最多 128 个有效闭合正体积块、外表面可由原 FACE 的分片历史解释、总体积守恒、内部公共面各有两个方向相反的归属，并按共享面核对连通。回包包含每块最小边长与最小面面积以及公共面面积。按当前工程尺度比较这些指标。
- 单件分块导出时关闭 STEP 外层装配，保留共享拓扑，避免 ANSA 打开文件后读不到几何面。导出后在同一 OCCT 进程独立读取新 STEP，核对每块几何摘要和公共面邻接、曲面类型与面积。`step_readback.shared_topology_verified=true` 对应 OCCT 的共享拓扑读回结果。换到 ANSA 后仍要核对单位、公共面身份和体块范围，必要时重建拓扑并回读。等端盖、分段和单块 Map 验收后再扩展。
- 输入身份、几何有效性、体积或共享拓扑核对失败时保留最后通过的方案，根据短边、薄片和闭合问题重新规划切面。外部工作进程限时 120 秒，超时或几何核对失败时没有新的 STEP 产物。
