# 原生 Batch Mesh 与 Feature Treatment

本文说明工作源码中的 Batch Mesh 接口。简单整 Part 初划优先使用 `ansa_batchmesh_shell` 的 `plan/apply`。命名 Session 创建与 Part 分配、Session 参数配置及整 Part 初始壳网格共用 ANSA 原生 Batch 流程。`deck` 用于核对当前模型并适配实体回读。一般写入和整 Part Batch Mesh 的公开验收覆盖 NASTRAN、ABAQUS、LS-DYNA。标准圆孔和限定圆角的单特征规则另见本页对应契约。执行遵循[任务与恢复](tasks-api.md)及[架构约束](../architecture.md)。

## 整 Part 初始壳网格

已识别且没有既有 FE 的整 Part 可用 `ansa_batchmesh_shell`。请求显式提供已绑定的目标与模型代次、`deck`、`name`、`part_ids`、模型单位下的正数 `target_length`、`element_type`（`mixed`、`quad` 或 `tria`）和 `time_limit_minutes`。先用 `action="plan"` 核对范围和条件，再用 `action="apply"` 提交同一设置、计划 SHA 和新的绝对 `.ansa` 备份路径。需要允许原生 Batch 调整目标周界时，计划和应用均须显式提供 `allow_target_topology_changes=true`。

执行在一个 ANSA 主线程任务内创建命名 Session、配置并回读参数、调用原生 Batch Mesh、核对实际壳网格及其 CAD 面归属。原生执行仅针对新建的 Session，并核对既有 Session 和 Part 归属。基础设置保留已有 Features、方向和已连接周界，关闭额外的 Feature Treatment。任务回执区分执行阶段、备份和实际 FE 结果。任务超时、部分完成或断线时，用原操作 ID 查询并回读现场。

目标 Part 已有 Session 归属时，计划和回执通过 `existing_sessions` 列明原归属。

复合应用使用首个写入前的同一份经验证备份。回执的 `face_coverage` 汇总各目标面的新增壳单元，`timings_ms` 分别记录预检、备份、创建、配置、原生 `RunSession`、回读和配置恢复，用于定位流程耗时。回读指标用于核对网格结果，工程质量按项目准则执行。

### 何时使用分段入口

需要配置自定义规则或执行已有命名 Session 时，调用下文的分段工具。

1. 查询当前目标。用模型摘要、Part 清单和 Features 状态确认范围、已有 FE 和识别状态。
2. 需要新建时创建 Session。按需配置 Session 参数或单个 Feature，再对指定 Session 提交执行计划和应用。配置计划已包含原参数，只有单独审计现有设置时才调用 `action="read"`。
3. 用逐面壳单元和可见性回读确认交付。工程验收按[项目质量准则](mesh-quality.md#模板与准则来源)检查目标壳单元。

## 新建 Session 与分配 Part

`ansa_batchmesh_session_create` 接收 `operation_id`、`expected_target`、`expected_model`、`deck`、`name` 和 1–1000 个唯一 `part_ids`。Part 为当前模型中的显式 `ANSAPART`。`apply` 要求当前模型已保存。名称长度为 1–128 字符，首尾空白和控制字符会被拒绝。按大小写无关比较拒绝已有 Session 名和原生保留名 `Default_Session`。

1. `action="plan"` 只读核对目标、Session 与分组现状、Part 和完整模型范围，返回 `plan_sha256`。
2. `action="apply"` 传入同一名称与 Part 集合、`expected_plan_sha256` 及新的绝对 `.ansa` 备份路径。Part 按 ID 顺序分配。工具备份后重验计划，调用一次 `GetNewSession`，逐项调用 `AddPartToSession`。
3. 通过原生独立回读取得 `session_id`、`member_part_ids`、`group_id` 和 `companion_session_id`。ANSA 2026.1.0 同时产生一个原生分组和空的 `Default_Session`，其卡片和归属一并返回。之前的同一 Part 如已属于其他 Session，其原归属会核对保留。
4. 使用返回的 `session_id` 调用 `ansa_batchmesh_session` 读取或修改参数。按单 Session 执行契约显式配置后，再用 `ansa_batchmesh_run` 执行。

此操作只创建和分配。原生新 Session 继承其默认网格参数，工具不会隐式把 `Existing Features` 改成 `Keep`。自定义 Scenario 编辑、向既有 Session 追加成员、重分配和执行属于独立操作。若创建或分配中途失败，回执保留已尝试的分配、可观察到的新对象和真实成员。查询原任务和实际状态后再决定如何处理备份，避免换操作 ID 重试。

## 已有 Session 参数

`ansa_batchmesh_session` 操作一个显式 `session_id`，支持 `read`、`plan`、`apply`。Session 可以来自现有模型或 ANSA Batch Mesh Manager；本工具不创建 Session、不分配 Part、不运行网格。

| action | 必要参数 | 行为 |
| --- | --- | --- |
| `read` | `deck`、`session_id`、`fields` | 读取指定参数，保留原生字符串/字符串列表形态 |
| `plan` | `deck`、`session_id`，以及 `parameters` 或至少一项结构化 Treatment 设置 | 只读核对，返回计划 SHA、原生参数和成员 Part |
| `apply` | 同一请求、`expected_plan_sha256`、新 `backup_path` | 备份并重验计划，更新后独立回读参数及CAD/FE保护 |

公共任务还须提供 `operation_id`、`expected_target`、`expected_model`，查询原任务终态后再使用结果。`plan`的SHA只适用于相同上下文、Session和请求，不能跨模型重开或设置改变复用。

原生参数白名单包含基础设置 `bm_features_handling`、`existing_mesh_treatment`、`element_type`、`target_element_length`、`macro_perimeters`、`orientation_definition`，以及 `recognize_holes_2d`、`stamps_apply_dm_representation`、六类处理开关 `treat_holes_2d`、`treat_fillets`、`treat_chamfers`、`treat_flanges_2d`、`treat_stamps`、`treat_special_perimeters`。成对规则的类别后缀为 `hole_2d`、`fillet`、`chamfer`、`flange_2d`、`stamp`、`special_perimeter`。

规则和Treatment必须**成对**提交，各为非空 `list[str]`，包括只有一条时。普通参数为字符串，不从GUI隐式取值。字符串采用当前版本原生defaults格式，工具不代替ANSA解释工程策略。修改共享Treatment可能影响引用它的多条规则，应先读取完整组并保留正确引用及顺序。

```json
{
  "action": "plan",
  "deck": 1,
  "session_id": 1,
  "parameters": {
    "rule_hole_2d": ["<刚读取的完整原生规则字符串>"],
    "treatment_hole_2d": ["<显式修改后的完整原生Treatment字符串>"]
  }
}
```

上例是结构示意，尖括号内容必须替换成真实原生值。先用`read`读取两组内容，再修改需要的字段；不把任意示例的Treatment引用号写死到其他Session。`SetSessionParameters`返回0仍需独立回读：2026.1实测中，单独提交Treatment或给重复字段传裸字符串会出现返回0却没有更新的情况。回读不一致按失败报告，保留可能的部分效果。

`Existing Features = Keep`保持已识别Part的Features，但对未识别Part仍可能启动原生识别；它不表示所有输入均不会识别。类型规则配置与单Feature独立规则分别管理。

### Holes 2D 圆孔节点数和 Washer Zones

`round_hole_nodes` 与 `round_hole_zone_widths` 对应命名 Session 的 `Holes 2D → Treatment`，作用范围为匹配 `Shape = Round` 的孔。`round_hole_nodes` 接受 `"auto"` 或最小为 `3` 的整数，使用原生 `circular segment` 分布。`round_hole_zone_widths` 按从孔边向外的顺序指定每道 Washer Zone 的径向宽度，使用模型长度单位。`[2, 3]` 表示内道宽 `2`、外道宽 `3`。

```json
{
  "action": "plan",
  "deck": 4,
  "session_id": 1,
  "round_hole_nodes": "auto",
  "round_hole_zone_widths": [2, 3],
  "parameters": {
    "bm_features_handling": "Keep"
  }
}
```

应用时使用同样的配置请求，提供计划 SHA 和新备份路径。工具启用 `treat_holes_2d`，首次把 Round 规则插在表首，后续更新同一条规则。只提交一个结构化参数时，保留另一个参数的现有设置。原有规则及 Default 的相对顺序和参数保留，ANSA 可重新分配 Treatment 编号。计划与回执包含原生参数，可用 `read` 显式回读 `treat_holes_2d`、`rule_hole_2d` 和 `treatment_hole_2d`。结构化参数与原生 Hole 2D 规则对或 `treat_holes_2d="false"` 互斥。

配置作用于之后运行的 Session。原生网格效果受模型和网格条件影响，执行后按实际孔周 FE 边界回读。标准圆孔夹具通过 20 节点验证，L 支架夹具中同一设置读回成功、实际仍为每孔 12 节点。[验收记录](../acceptance.md#2026-11-26-holes-2d-圆孔节点规则)

`Nodes=auto`、`Zones=[2, 3]` 已在 ABAQUS 标准孔板验证为两道闭合四边形环带。每道 24 个单元，中间接口共用同一组节点和边。复杂孔周的实际宽度及连接由原生网格和局部几何决定，按实际 FE 回读。[Washer Zones 验收](../acceptance.md#2026-11-26-holes-2d-washer-zones)

### 圆孔按直径分档

`round_hole_diameter_rules` 接受有序列表，每档含 `min_diameter`、`max_diameter`、`nodes` 和可选 `zone_widths`。最小孔径可为零，最大孔径须大于最小孔径。长度用模型单位。工具将范围交给 ANSA 原生 `Diam./Size` 筛选，节点数和 Zones 语义与上节一致。省略 `zone_widths` 时，该档关闭 Zones。

```json
{
  "action": "plan",
  "deck": 4,
  "session_id": 3,
  "round_hole_diameter_rules": [
    {"min_diameter": 7, "max_diameter": 9, "nodes": 12, "zone_widths": [1, 1.5]},
    {"min_diameter": 11, "max_diameter": 13, "nodes": 20, "zone_widths": [2, 3]}
  ]
}
```

每次提交替换此参数管理的分档，按提交顺序放在规则表前面。原有手工规则、旧版不分档 Round 规则及 Default 的相对顺序和内容保留。未匹配任何其他规则的孔使用原 Default。分档与不分档的两个 Round 参数分次提交。可通过 `read` 读取成对的 `rule_hole_2d` 和 `treatment_hole_2d`。

划分前应核对目标 Part 的 Session 归属。ABAQUS 对照中，同一 Part 同时属于两个 Session 时，显式运行其中一个 Session 后仍观测到旧的孔周离散。两档命中和 Default 回退均在 Part 只属于一个 Session 的副本上通过实际网格验证。[圆孔分档验收](../acceptance.md#2026-11-26-圆孔分档与圆角固定行数)

### 按直径阈值填小孔

日常可直接说“把当前模型里左侧安装支架上直径小于 5 mm 的圆孔填掉，先列候选”。调用方可按零件名查询原生 Part，再把查到的 ID 交给工具。若明确说“整个当前模型”，先列出满足契约的零件和候选孔。只有阈值、且目标可能涉及多个零件时，先列候选范围再确认。需要按孔位保留时，可用特征回读确认对应的 Feature，再传入排除列表。

`ansa_hole_fill` 在壳网格生成前处理显式 `part_ids` 内已识别的圆形 `HOLE 2D`。先识别选定的 CAD Part，再用 `action="plan"` 预览候选。NASTRAN 可用 [MCP 特征识别](model-features.md#受控特征识别)，也可在 ANSA 原生 Features 中准备已识别的 Part。填孔适用 NASTRAN 和 ABAQUS，目标 Part 须无既有 FE。每次最多传入 100 个 Part，计划最多选中 100 个小孔。

`max_diameter` 为正数，使用模型长度单位，只有原生卡片 `Diam./Size` 严格小于阈值的孔才可进入候选。例如模型使用 mm 时，传 `max_diameter=5` 表示填 ANSA 回读孔径小于 5 mm 的孔。原生识别值可能与名义尺寸略有偏差，计划会列出实际比较值。用 `exclude_feature_ids` 保留已知的安装孔、连接孔或其他功能孔。原生标记为连接、邻近或已有 Washer、Fill、Patch 的孔会跳过，计划给出跳过原因。连接相关识别能力取决于当前模型和已有特征标记。

首版处理同一张未冻结、未链接且不属于 VOLUME 的 CAD 面所拥有的内部孔边界。计划返回孔 ID、实际孔径、宿主 FACE 与 CONS，`apply_available=false` 表示无可填的候选。执行传相同的范围、阈值和排除列表，并附上计划 SHA 与新的绝对 `.ansa` 备份路径。

应用用已核对的 CONS 调用一次原生 `base.FillHoleGeom`，允许原生扩展宿主面。成功以独立回读确认计划内孔及原 CONS 消失、宿主面的内边界减少、其余 CAD/FE 和 Part／Feature 归属受保护为准。操作完成后可另行执行 Batch Mesh。若原生改动超出计划支持的宿主面扩展，回执报告部分或未知效果，按写前备份和原任务处理。

### 三维通孔按孔径分档

`hole_3d_diameter_rules` 使用 ANSA 已识别的直通 `HOLE 3D` 特征。每档用模型长度单位填写 `min_diameter` 和 `max_diameter`，用 `nodes` 指定周向节点数或 `"auto"`，用可选的 `zone_widths` 按从孔口向外的顺序给出各道环带宽度。省略 `zone_widths` 时该档关闭环带。

```json
{
  "hole_3d_diameter_rules": [
    {"min_diameter": 7, "max_diameter": 9, "nodes": 12, "zone_widths": [1, 1.5]},
    {"min_diameter": 11, "max_diameter": 13, "nodes": 20, "zone_widths": [2, 3]}
  ]
}
```

本请求中各档按输入顺序优先。孔径区间和直通筛选相同的既有规则在本次更新，同时保留其他规则的顺序、共享 Treatment 和原有 Default。一次最多输入 127 档，实际容量受保留的原生规则和 Treatment 数量限制。结构化输入与同族原生规则对、关闭 `treat_holes_3d` 或开启 `recognize_holes_3d` 互斥。用 `read` 核对 `rule_hole_3d`、`treatment_hole_3d` 和两个顶层开关，实际命中以孔口网格为准。

- **等径圆通孔**按孔径应用原生规则。
- **异径锥通孔**按 ANSA 卡片的两端孔径检查分档。涉及结构化规则时，两端从规则表前向后查找，首次命中须为同一档。例如 Ø8 和 Ø12 mm 的孔可使用 7–13 mm 档。如果同时配置上例的两条窄档，应将公共档排在它们之前。两端首档不同或仅一端命中时，Batch 在写入前拒绝运行。
- **台阶通孔**在 ANSA 将台阶两段各识别为一个等径、直通的 `HOLE 3D` 时，可按各段孔径应用各自的原生规则。台阶肩面与孔壁的连接由 ANSA 生成。

Batch 运行前检查原生参数回读和导出，拒绝启用填孔或沿环带切面。ANSA 划分时可分开周期孔壁，因此运行 `plan` 和 `apply` 均需 `allow_target_topology_changes=true`。结果回读 CAD 变更和组外保护。周向节点数、环带及孔壁共边以生成后的壳网格为准。[等径通孔验收](../acceptance.md#2026-11-27-三维直圆通孔分档与环带) · [锥孔与台阶孔验收](../acceptance.md#2026-11-27-三维锥孔与台阶通孔)

### 圆角固定行数

`fillet_rows` 接受正整数，在目标 Session 启用 Fillet Treatment，并将 Default 设为原生 `rows_option=specific` 的固定跨宽行数。已有筛选规则继续优先。Default 与其他规则共用 Treatment 时，工具为 Default 使用独立 Treatment，以保留筛选规则。结构化固定行数关闭 Default 的去特征和强制偶数行。`fillet_rows` 可与圆孔分档一同提交，与显式 `rule_fillet`／`treatment_fillet` 或 `treat_fillets="false"` 互斥。

实际跨宽行数以生成后的 FE 网格为准。已在 ABAQUS 的圆柱圆角面验证 `fillet_rows=4`，两端各有 4 段跨宽边。[圆角固定行数验收](../acceptance.md#2026-11-26-圆孔分档与圆角固定行数)

### 二维翻边按宽度配置

`flange_2d_rules` 接受有序列表。每条使用模型单位的 `min_width`、`max_width` 匹配已识别的 Flanges 2D。每条选择一种控制：正整数 `rows` 指定跨宽行数，正数 `target_length` 指定局部目标尺寸。该列表替换本工具创建的宽度规则，保留原有规则和 Default。重新划分后以实际跨宽边数、局部边长和相邻面共边为准。

```json
{
  "flange_2d_rules": [
    {"min_width": 7, "max_width": 9, "rows": 5},
    {"min_width": 10, "max_width": 14, "target_length": 2}
  ]
}
```

### 倒角和冲压

`chamfer_off: true` 将 Chamfer Default 的原生 `defeaturing_option` 设为 `off`，已有筛选规则继续优先。Session 处理开关开启时，执行门禁识别原生 `off`。

`stamp_rows` 将 Stamp Default 设为原生 `specific` 跨宽行数，关闭 Default 的去特征和强制偶数行，并关闭从 DM 库应用表示。Flat Top 的原生行数作用于周边圆滑过渡区，U-Top 的行数作用于整个冲压区域。以实际几何和 FE 跨宽行数验收。结构化选项与同类别原生规则对或关闭处理的请求互斥。

### 倒角锐化

在 `ansa_batchmesh_session` 中提交 `chamfer_sharpen: true`，工具启用 Chamfer Treatment 并将 Default 设为原生 `sharpen`。已有按宽度或角度筛选的规则保留并继续优先。该参数与 `chamfer_off: true`、`chamfer_split: true`、原生倒角规则对和 `treat_chamfers="false"` 互斥。

执行锐化时，在 `ansa_batchmesh_run` 的 `plan` 和 `apply` 中均传入 `allow_chamfer_sharpen=true` 和 `allow_target_topology_changes=true`。计划要求原生参数回读与 Session 导出均包含启用的 `sharpen`，并列出目标 Part 的候选 `CHAMFER` 及其 `FACE` ID。实际规则命中由 ANSA 决定。应用需要同一计划 SHA 和新备份路径。执行门禁拒绝未单独授权的倒角去特征及无法明确解析的去特征。

锐化可删除原倒角面并创建用于延伸邻接面的新面。运行回执包含目标拓扑变化及组外保护结果。对指定倒角的验收使用原始面、新锐边和两侧实际 FE 连接的独立回读。[锐化真机验收](../acceptance.md#2026-11-27-倒角-sharpen)

### 倒角切分

在 `ansa_batchmesh_session` 中提交 `chamfer_split: true`，工具启用 Chamfer Treatment 并将 Default 设为原生 `split`。已有按宽度或角度筛选的规则继续优先。该参数与 `chamfer_off: true`、`chamfer_sharpen: true`、原生倒角规则对和 `treat_chamfers="false"` 互斥。

在 `ansa_batchmesh_run` 的 `plan` 和 `apply` 中均传入 `allow_chamfer_split=true` 和 `allow_target_topology_changes=true`。计划要求原生回读与导出中的倒角规则一致，且至少一条启用的规则引用 `split`。通过 `preconditions.chamfer_split_candidates` 列出目标 Part 中候选的倒角特征及面 ID。实际规则命中由 ANSA 决定。应用沿用计划 SHA 与新备份路径，通过 `target_topology_changes` 回读实际变化，并核对组外 Part 的实体归属。

切分可在原倒角形面内创建新的 CAD 公共边。ANSA 可将切分后的 CAD 面归入同一个网格 Macro，壳单元可以跨越 CAD 切线。需要确定网格连接时，应核对实际单元边和节点。[切分真机验收](../acceptance.md#2026-11-27-倒角-split)

### 锐边间距与边带

`sharp_perimeter` 为已识别的 `Sharp` 类型 Special Perimeter 配置优先规则。`max_length` 写入 ANSA `max. target length`，实际间距还受网格调整和局部几何影响。`freeze_spacing: true` 使用已有周界离散，与 `max_length` 二选一。`zones` 可独立设置，也可与一种间距设置同时使用，按绝对 `first_height`、`growth_factor` 和整数 `layers` 生成各向异性四边形边带。结构化规则关闭周界合并和沿边带切面，原有规则及 Default 保留。重复设置时，未填写的间距或边带沿用这条锐边规则的已有值。

```json
{
  "sharp_perimeter": {
    "max_length": 2,
    "zones": {"first_height": 0.5, "growth_factor": 1.5, "layers": 3}
  }
}
```

规则读取返回原生顺序和重复字段。写入时同一字段的所有原生副本保持一致，独立回读允许 ANSA 补写相同的重复项。发现重复项值冲突时停止使用该复合规则。调用本结构化参数时，同类别原生规则对和 `treat_special_perimeters="false"` 互斥。

## 单 Feature 自定义规则

`ansa_feature_treatment` 默认 `action="plan"`，显式 `apply` 需要计划 SHA 和新备份。以 `part_id + feature_type + feature_id` 定位。设置或覆盖时提供与类别对应的一项完整原生字符串，须为非空单行且 UTF-8 不超过 16 KiB。

| 目标 | 参数与范围 |
| --- | --- |
| `HOLE 2D` | 目标的 `Shape` 须为 `Round`。`treatment_hole_2d` 设置或覆盖实例规则，`clear_treatment=true` 清除实例覆盖。清除请求须省略两个 Treatment 字符串。 |
| `FILLET` | `treatment_fillet`。仅限一张未网格的完整 CAD FACE 宏，使用固定行数。 |

圆角可从 `ansa_batchmesh_session` 读出一条完整的原生 `treatment_fillet` 串，保留原生编号及字段，设 `rows = true`、`rows_option = specific` 和正整数 `rows_number`。关闭去特征、长度控制、自定义畸变和强制偶数行，并保留这些关闭项的原生缺省子字段。启用 `Existing Features = Keep` 及圆角处理后，Batch 才能使用实例规则。最终分段需检查实际网格，原生 Batch 可能进一步调整离散。

接口将对应字段原样交给运行时原生方法，以下以圆孔为例。

```python
handler.set_custom_treatment(
    feature,
    {"treatment_hole_2d": native_string},
    apply_treatment=False,
)
```

该方法已在本机 ANSA 2026.1.0 核实。工具只提交配置，计划绑定当前模型身份、可观察的 Feature 卡片、成员和完整 CAD/FE 范围。完整实例规则目前无法直接读回，恢复原规则依赖本次模型备份。

清除时，工具向同一原生方法传入 `{"treatment_hole_2d": None}`，并设置 `apply_treatment=False`。目标孔在下一次 Batch 中按适用的 Session 规则处理，其他孔的独立覆盖保留。NASTRAN 双孔夹具已验证清除一个覆盖并保存重开后，孔周节点数由 10、12 变为 16、12。ANSA 的 `Mesh Treatment → Edit` 可在 GUI 查看规则。当前运行时尚未找到可靠的 Python 完整读回入口。[单圆孔清除验收](../acceptance.md#2026-11-27-单圆孔-treatment-清除)

对照已保存的覆盖与清除状态，Feature 卡片和成员、Session 参数以及完整 `.ansa_mpar` 导出均一致。这些读取无法确认单个圆孔的实例覆盖值或是否启用。[实例读回对照](../acceptance.md#2026-11-29-单圆孔-treatment-只读对照)

成功回包中的含义如下：

| 字段 | 含义 |
| --- | --- |
| `status="submitted_unverified"` | 原生调用已完成，可观察的范围保护通过 |
| `binding_readback="unknown"` | 尚未找到可靠的原生实例规则参数getter |
| `treatment_parameters_verified=false` | 不将提交的参数冒充独立回读值 |
| `mesh_generated=false` | 此调用未生成网格 |
| `post_batch_effect_verification_required=true` | 需要后续显式Batch运行核对实际效果 |

因此外层任务成功或内部`ok=true`不等于Treatment参数已验证或网格质量通过。异常后继续尝试范围回读；`unknown`、失败或不确定效果须查询原任务，不换操作ID重放。配置恢复也不等于模型回滚。

## 调用顺序与验收

先读取已有Features和Session规则，配置基础网格及类型规则，再按需要对具体Feature提交独立Treatment，保存模型后执行明确的Session。单Feature规则影响之后的网格处理；执行范围仍是Session输入Part等范围，不能缩写成“只修改这个孔”。

规则效果检查应对应其原生模式。例如孔周节点数要区分整孔/圆弧段分布，质量准则由用户或明确的配置提供。原生任务已运行、规则实际生效、质量达标和保存重开是不同结论。

2026-11-17已有Session参数公开MCP验证通过7个任务（6成功、1次陈旧计划预期拒绝），覆盖成对规则更新、范围保护、保存重开和参数回读；单Feature双孔配置另通过8个公开任务。最终Batch执行证据与支持边界见[验收记录](../acceptance.md)。

## 单 Session 执行

使用 `ansa_batchmesh_run` 执行已有命名 Session。简单整 Part 初划使用 `ansa_batchmesh_shell`，已有壳网格重划使用 `ansa_mesh_surface_remesh`。 [整 Part 初始壳网格](#整-part-初始壳网格) · [已有壳网格重划](surface-remesh.md)

`ansa_batchmesh_run` 对一个已有 Session 提供 `plan/apply`。必填 `session_id`、与原生 Session 成员完全一致的 `part_ids` 及 `time_limit_minutes`（1–60）。`apply` 另需新备份和计划 SHA。目标为已识别、无 FE 且包含 CAD FACE 的整 Part。Existing Features 为 `Keep`，Existing Mesh 为 `Erase`，方向和已连接周界策略为 `Keep`。已有网格的重划使用独立入口。

计划绑定完整 Session 网格参数和质量准则导出、当前模型范围、Part 成员及活动状态。临时导出保存在私有运行目录。执行调用一次 `RunSession`，之后回读实际 FE 归属、组外实体和配置恢复。`node_type` 和 `new_node_ids` 表示原生节点类型与回读的新增节点 ID。NASTRAN 还提供 `new_grid_ids`；LS-DYNA 从 `ELEMENT_SHELL` 的 `N1` 至 `N4` 等连接字段回读 `NODE`。返回码 1 表示原生已经运行。质量和工程用途按单独准则判断。中止或保护失败时保留 `partial` 及恢复标记。

原生 Batch 可以调整输入 Part 内部的周界、Hot Point、Feature 和网格离散。`allow_target_topology_changes` 默认 `false`，严格检查目标原实体。显式设为 `true` 时记录目标内部原生变化和已观察到的 Part 表示更新，`target_geometry_verified=false`。组外实体、原有节点和 FE 及 Part 工程定义仍接受严格检查。实例 Treatment 效果需按目标 Feature 检查。ABAQUS 的公开整 Part 结果见[验收记录](../acceptance.md#2026-11-26-abaqus-整-part-初始壳网格公开-mcp-验收)。

原生试验中，加入 Session 的单个 `FACE` 能从成员列表回读，但 `RunSession` 返回 1 后仍是零壳单元。同一 ABAQUS 夹具的整 Part Session 生成了壳网格，GUI 的 `Batch → Macros` 也通过了只划分选中 Macro 的回读。公开工具的适用范围以本节契约为准。[原生对照记录](../acceptance.md#2026-11-26-原生-batch-单-macro-与命名-session-对照)
