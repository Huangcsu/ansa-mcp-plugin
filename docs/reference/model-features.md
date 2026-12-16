# ANSA 原生 Feature 查询与识别

`ansa_model_features_status` 和 `ansa_model_features_list` 读取数据库中已有的原生 Feature。两个工具读取当前活动 deck 的显式 Part。可选关联证据支持 NASTRAN、ABAQUS 和 LS-DYNA，在所属 ANSA 主线程执行，复用任务、模型上下文及 Journal。查询不调用 `recognize/clear/update`，不修改 Part Treatment、网格设置、可见性或几何。空清单不能证明几何中没有孔或圆角。

两个工具都提供 `operation_id`、`expected_target`、`expected_model`、`deck`、`part_ids` 和 `ttl_seconds`。Part 范围为 1 至 100 个唯一正整数 ANSAPART ID，不支持 `all/visible`。`ttl_seconds` 默认 300。缺失 Part、错误 deck 或非法范围在构造 `FeatureHandler` 前拒绝。公共身份和任务状态见[任务与 API](tasks-api.md)。

最多允许 10000 条 Part/Feature 归属记录，超出时明确失败，不截断成完整结果。

## 状态查询

`ansa_model_features_status` 为每个 Part 返回原始 `features_status`、Part 标识、卡片字段、`feature_count` 和 `counts_by_type`。

- `query_status="ok"` 表示 Feature 集合读取成功。
- `query_status="failed"` 时 `feature_count/counts_by_type` 为 `null`。
- `Not Recognized`、`Recognized` 且零 Feature、读取失败分别保留。
- `collection_complete` 表示所有指定 Part 的 Feature 集合均读取成功。
- `complete` 还要求本次 Part 卡片读取没有错误。

归属来自 `FeatureHandler.get_features_of_part(part)`，不依赖可能返回 `None` 的 `GetEntityPart(feature)`。

## 清单查询

`ansa_model_features_list` 在状态结果上增加分页 Feature 清单。

| 参数 | 要求 |
| --- | --- |
| `feature_types` | 默认 `null`，或 1 至 32 个唯一原生类型名，按原值筛选 |
| `fields` | 默认 `null`，读取存在的常用名称、尺寸、半径、角度及 Treatment 字段。`[]` 只读标识与可用字段名，或显式指定最多 32 个唯一字段名 |
| `offset` / `limit` | 严格整数，offset 大于等于 0，limit 为 1 至 200，默认 0/100 |
| `include_contents` | 严格布尔，默认 `false`。`true` 启用首批三类原生关联 |
| `expected_snapshot_sha256` | 默认 `null`，或 64 位小写 SHA-256。必须同时启用 `include_contents` |

每条 `features` 记录含 `part_id`、`entity={deck,type,id}`、`card_fields`、`fields`、`unavailable_fields` 和 `errors`。先读 `card_fields`，再请求存在的字段。不同类型可以具有相同 ID，必须保留类型和模型上下文。字段不在卡片定义中时列为不可用，读取、非有限数值或序列化失败记录为错误，不补零或 `false`。每条卡片返回预算为 32 KiB。

记录按 Part ID、Feature 类型、Feature ID 排序。`total` 是筛选后的归属记录数，集合不完整时为 `null`。`observed_total` 仅统计实际读取记录。偏移分页实时读取，模型变化后应从 offset 0 重查。

结果超过 192 KiB 时返回现有证据存储的 `report_id/sections/summary`，通过 `ansa_mesh_evidence_page` 读取。报告始终 `usable_for_mutation=false`，模型上下文改变后拒绝读取。

## 基础只读关联

`include_contents=true` 扩展清单，不增加公开工具，不改变默认查询或受控识别。首批支持 `FILLET`、`CHAMFER`、`HOLE 2D` 三类数据库 Feature。

每条 Feature 增加以下字段。

- `contents` 保留原生成员引用。
- `face_ids` 和 `cons_ids` 保留直接成员及 CONS 相邻 FACE 的实际范围。
- `face_parts` 保留关联 FACE 的原生 Part 回读。
- `source` 记录归属、完整卡片与 contents 的读取方法。
- `contents_status`、`evidence_status` 和 `validity` 分别表示关联读取、证据完整度与当前性。
- `association_errors` 与卡片 `errors` 分开保留。
- `model_revision` 绑定实例/会话、授权、模型代次、声明范围及 `snapshot_sha256`。

证据组合 Part 库存与状态、完整 Feature 卡片和 contents、关联 FACE 的 CAD 导出与边界拓扑。直接 CONS 以及 HOT POINT 必须被边界证据覆盖，否则为 `partial/unknown`。`geometry_snapshot_sha256` 和 `cad_export_sha256` 分别保留。该证据只覆盖声明范围与导出精度，不证明识别参数或分类已随当前几何更新。

| `evidence_status` | 含义 |
| --- | --- |
| `ok` | 声明关联与范围证据完整可读，`validity="current"` |
| `empty` | 完整读取后筛选范围无 Feature |
| `partial` | 部分字段、卡片、成员或边界证据不可完整核对 |
| `unreadable` | 已知对象的 contents 读取失败，`contents=null` |
| `unsupported` | Feature 类别或成员表示不在首批关联范围 |
| `stale` | 与调用方旧指纹不一致，`complete=false` |

首次关联查询取得 `snapshot_sha256` 和 `report_id`。后续同范围查询可携带 `expected_snapshot_sha256` 比较旧指纹。失配时返回当前观测数据和 `stale` 标志，旧关联不能继续作为当前依据。证据页读取会重新核对库存、完整卡片、contents、关联 FACE 拓扑和 CAD 导出一致性，变化或不可读时拒绝旧页。

关联详情限完整筛选范围 200 个 Feature、5000 个 contents 引用及 8 MiB 最终详情。分页不会绕过捕获预算。CAD 指纹要求关联 FACE 已有 Part、数据库已保存、当前模型单位为 millimeter 且原生导出可用。条件不足时保留可读内容和原因，证据为 `partial/unknown`。

参数及自适应语义的几何观察、圆心、圆柱轴、特征对距离和厚度取样不在本次交付范围。

### 附属壳单元回读

在 `include_contents=true` 的 CAD 关联查询中，`FILLET`、`CHAMFER`、`HOLE 2D` 的原生 `contents` 可能包含附属壳单元。`contents` 始终保留原生成员。验证通过时，同时返回以下两组字段。

| 字段 | 含义 |
| --- | --- |
| `cad_contents` | 原 `contents` 中的 FACE、CONS 和 HOT POINT，用于 CAD 关联取证。 |
| `attached_fe` | `status="verified_membership"`、实际报告的附属单元引用 `members`、原生宏来源 `macro_sources` 和核对方法。按当前 deck 读取 `SHELL` 或 LS-DYNA 的 `ELEMENT_SHELL`。 |

原生回读要求每个涉及的宏由该 Feature 的直接 FACE 完整覆盖。每个报告的壳单元须由这些宏返回，且与 Feature 属于同一 Part。成员越界、宏不完整或归属无法核对时，检查 `errors.geometry` 与 `evidence_status`；此时没有已验证的附属清单。无附属壳单元的 CAD 查询沿用原结果形态。

`attached_fe` 的验收范围限于原生归属。获取网格坐标、连接、质量和连续 CAD 覆盖需要对应的独立证据。成员和宏归属随关联快照一起复核。

## 受控特征识别

`ansa_model_features_recognize` 复用公共上下文、deck、Part 和 TTL 参数，默认 `action="plan"`，只读取计划；`action="apply"` 实际调用一次原生识别。

| 参数 | 要求 |
| --- | --- |
| `feature_types` | 从下表显式选择同一建模模式内的唯一类别 |
| `modelling` | `Shell` 或 `Solid`。仅选择 FILLET、CHAMFER 或 HOLE 2D 时允许省略，沿用当前 ANSA 设置。其他类别要求显式提供 |
| `input_kind` | 默认 `cad`。仅 `modelling="Shell"` 且单选 `RIB 2D` 时允许 `shell_mesh`，计划和应用使用相同输入类型 |
| `parameters` | 所选每类的完整参数组，见下表；不提供未选类别的有效参数 |
| `action` | `plan` 或 `apply`，默认 `plan` |
| `expected_plan_sha256` | apply 必须提供本请求最近计划返回的 64 位小写 SHA-256；plan 不接受 |
| `backup_path` | apply 必须提供新的绝对 `.ansa` 路径，不得覆盖现有文件或当前数据库；plan 不接受 |

| 类别 | 模式 | 必须明确提供的参数 |
| --- | --- | --- |
| `FILLET` | 两者 | `fillet_max_radius`、`fillet_min_angle` |
| `CHAMFER` | 两者 | `chamfer_max_width`、`chamfer_min_angle`、`chamfer_max_angle` |
| `HOLE 2D` | Shell | `hole_max_diameter`，首版范围为标准圆孔 |
| `HOLE 3D` | 两者 | 无附加参数 |
| `SPECIAL PERIMETER` | 两者 | `special_fe_break_angle`、`special_geom_break_angle`、`special_sharp` |
| `STAMP` | 两者 | `stamp_max_height`、`stamp_max_size` |
| `FLANGE 2D` | Shell | `flange_2d_min_width`、`flange_2d_max_width` |
| `FLANGE 3D` | Solid | 无附加参数 |
| `RIB 2D` | Shell | 无附加参数 |
| `LOGO` | 两者 | `logo_max_height`、`logo_max_size`、`logo_allow_base_fillets`、`logo_base_fillet_min_angle` |
| `FASTENER` | Solid | `fastener_embedded_bolts`、`fastener_embedded_clips`。计划检查 ANSA DM 根及可查询的 Fastener `common` 表示 |

没有附加参数的类别可传 `parameters={}`。角度用度且小于 180，长度采用模型单位。最小和最大值有严格顺序，二维翻边的最小宽度可为 0。数值须有限，布尔开关须显式填写。按实际调用读取生效设置，保持严格垫圈模式，暂关闭孔连接、翻边邻近和其他图中未开放的识别变体。特殊周界首版采用 Shell／Solid 的 Sharp 开关，以及几何和 FE 转折角。始终使用 `lock_fe_perimeters=True`。

### 前置范围与计划

在 NASTRAN、ABAQUS、LS-DYNA、ANSYS 或 OPTISTRUCT 中使用显式 Part，写入遵循当前模型许可。调用范围与实际验收分别见[工具 Deck 支持](../tools.md#deck-支持)和[验收记录](../acceptance.md)。默认 `cad` 要求所选 Part 含 CAD FACE 且无 FE 单元。`shell_mesh` 要求所选 Part 无 CAD FACE，至少有一个壳单元且所有单元均为壳单元。组外既有模型实体始终纳入保护。对于依赖正确法向的三维孔、三维翻边和凹凸判定，输入应使用已正确定向的几何。识别操作验证现有 Feature 的卡片、归属和原生成员。ANSA 2026.1.0 的 Python 识别会清除目标 Part 中未启用的类别，因此计划、写入以及备份后的前置条件检查会拒绝遗漏已有类别的请求。

[Ribs 2D 与 Fasteners 真机补验](../acceptance.md#2026-11-18-ribs-2d-与-fasteners-真机补验)记录了不同输入的原生行为。独立紧固件可以在提供 DM `common` 条目的情况下得到原生 `FASTENER FEATURE`，该夹具的公开 apply 在原生识别后的面域回读失败，模型可能已有变化。Fasteners 的公开 MCP 修复和验收暂缓。

计划指纹绑定请求、当前目标授权/模型、原有实体和 Feature 内容、相关全局设置。apply 重新计算并核对，备份后再次核对；模型、设置或请求改变即要求重新计划。模型必须已有可校验的数据库路径。范围快照复用既有完整捕获，受 10000 模型实体、配置的 scope 字节预算及 24 MiB 复合识别证据预算限制。

### 执行与回读

识别前创建并核验新模型备份，再保存 Mesh Parameters 文件。临时设置应用后独立回读有效值；结束或异常时分别尝试 `ReadMeshParams` 和原始 BCSettings 恢复并回读。文件恢复失败时不能因部分字段一致而报告恢复成功。

原生 `recognize()` 返回 `None`；结果以独立回读为准。允许所选 Part 的 `Features Status` 改变以及新增所选类型 Feature。`shell_mesh` 另允许 ANSA 新建仅与所选 Part 的壳单元相邻的 FE Perimeter，`created_fe_perimeters` 回读其实体、相邻 SHELL 和 Part ID。识别前后的既有 FE Perimeter 卡片及相邻 SHELL 均参与保护。原有 Feature 的类型/ID、卡片、Part 归属和 contents 必须保持，其他模型实体仍受保护。启用的类别可以返回零匹配。

Feature→contents 使用 `CollectEntities(feature, "__ALL_ENTITIES__")`，返回实际原生引用及 `contents_read_method`。已有类别的保护对比包含整个记录。新 Feature 的 FACE 和 SHELL 等实体按原生 Part 验证，CONS 和 Hot Point 通过相邻 FACE 核对归属。壳网格上的 FE Perimeter 成员通过 `mesh.GetFEPerimeterShells` 和相邻 SHELL 的 Part 归属核对。空成员、读取失败、成员越界或已有 Feature 改变时传回失败及可知效果。

成功回执包含 `plan_sha256`、`parameters_sha256`、`backup`、`settings_used/settings_after`、`settings_restored`、`scope_verified` 和按类型计数。 `created_features` 包含新建 Feature 的类型、ID、Part、卡片及成员。 `summary.observed_matches_by_type` 表示选定 Part 当前读到的各请求类别数量，可以为 0。大结果用 `ansa_mesh_evidence_page` 查询完整回执。

失败保留已知阶段及前后回读，`possible_effects/recovery_required` 表达可能的模型变化；配置恢复不是模型回滚。不自动 clear、重试识别或打开备份。超时或结果未知先查询原 operation_id/task_id。
