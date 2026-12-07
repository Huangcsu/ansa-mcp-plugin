# Gmsh 结构网格试划

用低密度小块组试划比较外部 CAD 分块或边分段。适用于实际决定仍受网格流、两侧分段或公共面接续影响的候选。方案明确且可直接用 ANSA 验证时，跳到 ANSA 试划。已有验收 FE 或冻结接口的局部返工沿用 ANSA 路线。

## 选范围和环境

- 用通过几何回读的 STEP 以及对应 `plan.yaml` 修订，复杂方案先完成[分块评审](partition-review.md)。只选能回答当前问题的关键块。比较共形接口时加入共享该面的直接邻块，同一次划分两侧。候选对照尽量保持相同的空间范围、相当的网格密度和相同的质量指标。
- 从仓库根目录优先用 `.venv/Scripts/python.exe`（Windows）或 `.venv/bin/python`（Linux/macOS）在独立进程里运行试划脚本，记录 Gmsh 版本。其他宿主可使用自己的 Gmsh 解释器或命令行。缺少 Gmsh 时可继续 ANSA 验证。

## 试划并回读

1. 用 `gmsh.model.occ.importShapes` 读取 STEP 并同步。按包围盒、体积和公共面邻接对应到计划里的块名。工作副本只包含目标块及必要邻块。核对接口在 Gmsh 中由两块共用。若导入后重合面各自独立，可在副本用 `occ.fragment` 统一并重新同步，回读体块与公共面后再设置分段。Gmsh 的实体标签随重建变化，按几何重新定位。记录是否执行过重建。
2. 对符合 Transfinite 拓扑的块，先通过 `setTransfiniteCurve` 设定周界点数，一条边有 `n` 段时使用 `n+1` 个点。共用边设一次，明确对应方向及加密侧。然后设置 `setTransfiniteSurface`、`setRecombine` 和 `setTransfiniteVolume`；必要时给出能确认的逻辑角点。只在这个小模型生成三维网格。[Gmsh 分段与 Transfinite 示例](https://github.com/gmsh-project/gmsh/blob/master/tutorials/python/x2.py) · [公共面分区示例](https://github.com/gmsh-project/gmsh/blob/master/tutorials/python/t16.py)
3. 逐个目标块读取实际体单元类型和数量。逐个共形接口核对两侧完整单元面和节点 ID，检查漏接、重复及尺寸突变。以 `minSICN` 等明确命名的 Gmsh 指标定位畸变，保留关键剖面。以六面体为目标时，三角面或非六面体单元须显式记录。生成调用返回成功后仍做这些回读。
4. 出现问题时定位到 CAD 共拓扑、逻辑边和角点、分段不相容或局部单元畸变。Gmsh 对某种拓扑不支持时，记录受限范围并用 ANSA 单块试验判断 MapBlock 可行性。缺陷由切面或接口设计造成时，回到该决定并更新计划修订。

## 交接给 ANSA

- 在 [`acceptance.yaml`](block-group-handoff.md#验收记录-acceptanceyaml) 的 `evidence.reports` 引用报告或 `.msh`、剖面。记录 STEP 路径与 SHA-256、候选与计划修订、Gmsh 版本、块和接口范围、端面与分段、实际单元类型、节点及面片连接、质量指标及坏单元位置。把试划结论写入 `checks`，涉及质量阈值时说明试验口径。方案未运行或不适用时保留对应状态。
- 交给 ANSA 的输入是选定的 STEP、块与公共面的定位、端面和边分段计划。用 ANSA 重新核对端盖、网格流、完整接口和项目质量准则。Gmsh 的 `minSICN` 和 ANSA 的 Jacobian 分别记录，ANSA 检查点及接口状态由原生回读更新。
