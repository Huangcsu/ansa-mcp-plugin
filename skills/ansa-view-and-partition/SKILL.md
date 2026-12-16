---
name: ansa-view-and-partition
description: >-
  复杂六面体网格划分的几何切分与 ANSA 实景取证子技能。用于比较候选切面，在干净单实体 STEP 上用 CadQuery/OpenCascade 真试切，在同一已绑定的 ANSA 窗口原位切分或备份后新建模型导入，并核对切后拓扑、按首验问题试做单块或最小关联块组。也适用于评审分块方案和处理主线程超时或结果未知。CadQuery/OCP STEP partition, ANSA canvas evidence, and scoped MapBlock trials.
---

# 几何切分与 ANSA 实景取证

**核对已绑定窗口 → 选定分块方案 → 备份后在同一窗口实施 → 回读分块 → 按首验范围试映射。** 实施方式分为原位切分和在同一窗口新建空模型后导入。评审任务交付已验证的候选及待查项，实际写入按用户任务范围执行。

## 1. 确认工作基线

1. 需要操作 ANSA 时，先调用 `ansa_connection_status` 核对 `active_target`。无绑定时查看候选；多个窗口且目标不明确时列出模型、PID 和 deck 让用户选择。用确认的 `instance_id` 和最新 `selection_token` 调用 `ansa_target_select`，核对返回目标后再用 `ansa_model_snapshot` 读取数据库路径、版本、deck 和模型代次。没有候选时按[窗口规则](../ansa-best-practices/SKILL.md#使用已连接的-ansa-窗口)处理。执行复杂六面体写任务用 `ansa_hex_workflow(action="begin")`，`full` 和 `volume-mesh` 提供该入口。仅在 STEP 文件上执行 `preview` 或 `export` 时可以直接进入第 2 节。
2. 用 `ansa_model_summary` 记录全局基线。按位置、孔径或局部范围定位实际 FACE，读取 FACE/CONS/HOT POINT 拓扑、端点、曲面参数及已有 FE。可按需用 `ansa_geometry_select`、`ansa_model_inspect(action="face_properties")`、`ansa_geometry_features`、`ansa_mesh_faces`、`ansa_mesh_scope_read`。已有 VOLUME 再按块读取归属和 `ansa_mesh_map_block_inspect`。
3. 续做时先核对原任务与最后一个已验收检查点。出现 `running`、`unknown`、`recovery_required` 或可能已落写的失败，先按[任务恢复](#8-主线程超时或结果未知)处理。备份与检查点按[导览](../ansa-best-practices/SKILL.md#控制备份数量)管理。

## 2. 试切并选定实施方式

未划网格的目标沿 STEP 副本路线试切。当前模型已有部分 FE、冻结或已播种接口时，保留当前模型，按[逐刀验收](#6-一刀一提交逐刀验收)在明确授权范围内原位试切。原位试切前记录候选切面、影响范围及保护对象，并核验备份。缺少原位试切授权时交付拟切草图或待查证据，实际分块评审等待实证。

### 准备未划网格几何的源 STEP

外部试切前按以下三态处理。视图截图不能替代可回读的源 STEP。

1. **存在同版 STEP。** 核对来源文件、目标模型和待划范围确属同一版后复用，记录绝对路径与 SHA-256。已有几何修改或版本关系不明时转下一态。
2. **可交互绑定窗口需要导出。** 在已绑定窗口显示目标的完整几何并回读可见范围，包括所需闭合体域的全部面。按工具契约调用 `ansa_model_export(format="STEP", scope="visible", overwrite=false)`，传入新的绝对 `.step` 路径及最新绑定、模型代次。该入口调用原生 `base.SaveFileAsStep`，需要用户在同一绑定窗口确认已有 `Output Parameters` 弹窗。Agent 沿原 `operation_id` / `task_id` 查询，不点击该弹窗。`SaveFileAsStep` 的返回码为常量 0，所以须继续核对任务终态、ISO-10303-21 文件内容、可见 CAD 数量和 SHA-256。 [文件工具契约](../../docs/reference/operations.md#模型生命周期与文件)
3. **无人值守且没有可核对源 STEP。** 停在源几何阶段，说明缺少同版 STEP 或需要获得授权后由用户在绑定窗口完成导出。不得凭截图、估算或未经核验的替代文件继续试切。

无论采用哪一态，都用外部 CAD 回读最终 STEP，核对单位、位置、完整闭合体域和待划范围。当前 `ansa_cad_partition` 的输入为单个有效 solid。多个实体时，只有能按工程范围独立处理的完整单实体才分别取出验证。无法得到符合契约的范围时，记录缺口并停在几何阶段。

### 比较候选并发布拟实施的分块

1. 由 Agent 根据工程轮廓决定切面、切割顺序和拟定流向。平面切用 `kind="plane"`，给出 `origin` 和非零 `normal`。可能穿透其他区域或只允许局部切口时，用 `kind="sheet"` 与四个按周界顺序排列的共面角点。
2. 对每个实质不同的候选用 `ansa_cad_partition(action="preview")`，传入 `source_path` 和完整、有序的 `cuts`。核对闭合块、公共面、影响范围、短边和薄片，记录 `plan_sha256`。组合失败时保留失败切面及警报，在同源同容差下用通过的子组合定位问题。仅在有几何依据时更改切面或改用局部切片，再验证完整候选。子组合通过只说明其自身可行。
3. 发布供[分块评审](../ansa-partition-review/SKILL.md)或导入的 STEP 时，用同一源文件、切面、容差和 `expected_plan_sha256` 调用 `action="export"`，传入新的 `output_path` 和 `prepare_review=true`。核对 `step_readback.shared_topology_verified=true`、公共面两侧块号和文件 SHA-256。使用返回的回执和计划草稿，补充选定切面、预期块数、首验范围及实施方式。切面发生变化后重新试切。旧版本无此参数时手动保存完整回执。
4. 外部脚本的另行导出须对最终 STEP 做等效独立回读，确认闭合体、源外形和体积、实际共面的两侧归属及共享面连通与同版试切一致，并记录证据和文件 SHA-256。逐块独立导出后组装但未验证共享拓扑时，只能用于探索。无法完成同等核验时，保留失败证据并停在候选设计。

`ansa_cad_partition` 使用外部 CadQuery/OpenCascade Python。部署侧通过 `ANSA_MCP_CAD_PYTHON` 或服务启动参数 `--cad-python` 指定解释器；不可用或缺少 CadQuery/OCP 时，报告配置阻塞及宿主实际错误，不把依赖安装到 ANSA 内嵌 Python，也不改走未经试切的几何假设。

## 3. 在同一窗口导入试切 STEP

1. 核对选定 STEP 的 SHA-256 与同版共享拓扑回读，确认没有待查的写入。调用 `ansa_hex_workflow(action="propose", review.phase="switch")`，提交计划修订及哈希、STEP、导出回执、试切 `cad_plan_sha256` 和新备份路径。外部回执另传 `source_step_path`。需出评审图时提交同版 PNG 及哈希。请用户核对当前窗口、方案及文件，点击插件面板的「确认当前阶段」，再以 `status` 查本 `review_id` 已为 `approved`。一次确认覆盖备份、新建和指定 STEP 导入。须保留既有 FE 或关联关系的局部操作沿用当前模型。
2. 用 `ansa_model_new(preservation="backup", backup_path=...)` 一次完成当前模型备份和新建。`backup_path` 使用本任务目录下新的绝对 `.ansa` 路径。核对备份回执与文件，再用 `ansa_model_snapshot` 确认仍是原窗口并取得空模型的新代次。同一状态无需在 `New` 前另做一次 `autosave`。
3. 确认空模型没有待保留的几何、网格或用户改动。用新代次调用 `ansa_model_import(format="STEP", mode="replace", preservation="discard", require_empty=true, expected_source_sha256=...)`，SHA-256 使用批准回执中的 `step_sha256`。导入前 ANSA 桥接再次校验文件 SHA-256 和数据库为空。`discard` 只用于这里已确认的空模型。
4. 导入后刷新模型快照，按新代次核对单位、Part、实际体域、FACE/CONS、公共面和端盖，按几何位置和邻接关系解析实体 ID。相符后用切换时的同一计划文件完成[首验写入检查](../complex-hex-meshing/references/block-group-handoff.md#首验写入检查)。失败或未知时先查原任务及当前模型。确认需要恢复已验证备份时，先处理待查写入并在面板上确认结束受控任务，随后在同一窗口按文件工具契约恢复，再用新代次接续。

## 4. 取得真正的画面

- 先看整件等轴测，再看目标局部正视或剖面。斜孔增加垂直孔轴的视图和孔出口或厚度变化处剖面。标清观察方向、剖切位置、单位、目标块和相邻保护区。切前和切后保留同方向的关键视图。
- 通过 `ansa_view_capture` 在绑定窗口取得原生画布。传入新的 `operation_id`、最新 `expected_target`、`expected_model` 和 `view`，可选 `current`（当前，默认）、`front`（正视）、`left`（左视）、`top`（俯视）、`isometric`（等轴测）。回执为 `queued` 或尚无终态时，沿原任务调用 `ansa_task_query`。
- 局部问题优先对已显示的 FACE、SHELL 或 SOLID 使用 `focus`。若目标隐藏或遮挡，先确认改变显隐的授权和适用类型，再按[获取绑定窗口视图](references/capture-view.md#标准入口)处理。
- 成功回包必须包含 MCP `image/png` 像素及元数据。图像只通过 MCP content 传输，JSON 元数据不含 ANSA 文件路径。核对视图、目标和模型与请求一致，并实际查看像素中的范围、方向和遮挡。标准视角或局部取景后检查相机恢复状态。单张 PNG 上限为 384 KiB，超预算时按原画布比例缩小。
- 需要几何剖面时，把[经核验的同版 STEP](#准备未划网格几何的源-step)交给外部 CAD，记录 STEP SHA-256、剖切原点和法向，并标明这是外部 CAD 证据。已划 FE 的网格流、单元形状或接口判断依赖绑定窗口画布时，外部 CAD 剖面不能替代；缺少所需 `image/png` 时把该证据及其结论标为 `incomplete`。
- 网格流程不调用 Computer Use，不以桌面截图、鼠标键盘自动化或 GUI 自动化切换视角、确认弹窗或处理失败。模型或绑定变化、无法取得像素、`-nogui`、工具不可用时，保留原生拓扑回读并将视图证据标为 `incomplete`。旧部署的[只读兼容取证](references/capture-view.md#旧部署兼容路径)仅适用于未启用受控任务的取证场景。
- `ansa_model_snapshot` 用于取得模型上下文。画面需与同范围原生回读交叉验证。遮挡、重合曲线或外部重建图只能提供对应的视觉线索，坐标、端面归属和实际共拓扑由模型确认。

## 5. 定义一刀及其验收条件

1. 根据真实轮廓、孔轴、壁厚、切接位置和现有公共面，定核心块、必要邻块和第一刀。记录 `plane.origin`、`plane.normal`、显式目标 FACE、保护面、预计切开边链及接口两侧归属。对称性以几何变换对应核对，单凭相等面积不决定减半。
2. 当切面位置不明确时，比较能改变过渡空间、端面对应或后续分块的候选。优先在稳定直段形成易接续的平面，核对切面确实穿过预期面，并检查是否与孔壁相切或沿已有 seam 重叠。查看交线是否在退化点汇聚，切后是否会留下短边、尖薄面或开口。斜孔同时检查孔轴法向截面和实际出口轮廓，圆截面与斜面上的椭圆出口分别处理。多个切面汇聚时，检查实际边长、夹角和闭环。
3. 保存当前 `plan.yaml` 修订，记录本刀预期变化和保留对象。写前准备新的可恢复 `.ansa` 备份，核对关联的已验收网格、冻结面和工程边界。工具只接受限定 CAD 时，先切不碰已验收边界的一刀。涉及共用边界修改时，先界定影响双方的块组。

## 6. 一刀一提交，逐刀验收

1. ANSA 内切分优先用 `ansa_geometry_partition_plan`。按[结构化网格工具契约](../../docs/reference/structured-meshing.md)核对 deck、同一 Part 及属性下未划、未冻结的显式 FACE、保护范围和平面。需要生成切面边界时核对 `produce_plane_faces`。静态计划提供写入前置检查，几何结果由原位试切后的回读证明。
2. 用 `ansa_hex_workflow(action="propose", review.phase="partition")` 提交本刀计划和显式 FACE，`readback_operations` 引用本刀的原生 plan 操作 ID。面板确认后，用该原生回执的 `plan_sha256`、新备份路径、实时绑定和独立 `operation_id` 提交 `ansa_geometry_partition_apply`。专用工具拒绝时区分契约限制与几何问题，保留已选方案。确能保留所需对象并已获换模授权时，可转[同窗口导入](#3-在同一窗口导入试切-step)。两条路都不满足条件时在几何阶段记录阻塞。
3. 每刀后重新定位 FACE、CONS 和关联 FE。检查实际切线与闭环、预期共用边和面归属、短边及最窄剩余区域、组外 CAD 与已有节点/单元。预期得到完整体域时核对有无开口、重叠和细长余块。需要粘合或重建拓扑时，显式限定受影响实体，另起任务并复核归属。
4. 用独立回读与 `ansa_view_capture` 的同视角 `image/png` 更新 `acceptance.yaml`。需要 FE 画布判断但像素缺失时，将对应验收项标为 `incomplete`。核对新几何和保护范围后，以新拓扑计划下一刀。只有需要跨阶段恢复或交接时才额外保存检查点。出现短边、薄片或公共面歧义时，回到最后通过的切分，修改切面位置、方向或顺序。

## 7. 试映射单块或最小关联块组

- 按[复杂分块判据](../complex-hex-meshing/SKILL.md#复杂分块判据)确定是否评审。需要评审时，按[几何分块评审图子 Skill](../ansa-partition-review/SKILL.md)核对同版 PNG 与计划已获用户确认，再提交首次试映射。
- 按[首验范围规则](../complex-hex-meshing/SKILL.md#确定首验问题和最小关联块组)选定单块或必要块组。在准备 MapBlock、写分段、生成面网格或试填前完成[首验写入检查](../complex-hex-meshing/references/block-group-handoff.md#首验写入检查)。试映射前核对当前目标和模型代次、同版计划、首验范围的实际闭合体域与公共面。分块未落实或回读不符时停在几何阶段，整件 MapBlock 和 AutoSplit 不能代替这项核对。
- 逐块解析完整边界及必要相邻接口，写明源面组、目标面组、侧面组和层数方向。六个逻辑侧面可能由多张 FACE 组成。核对端面与侧边链对应、公共边分段、预期 Quad/Mixed 拓扑和组外保护。
- 单块适用时使用 `ansa_mesh_map_block_prepare` 的 plan/apply。多块按实际契约逐块准备，或使用明确支持该块组的入口。复杂端盖需显式指定时，先核对已有 VOLUME 的 caps 操作。切分、MapBlock 准备和填充分开提交。工具覆盖缺口记入阻塞，保持当前受控任务和已验收范围。
- 使用正式目标尺寸及分段。先回读实际 VOLUME、`master/slave/round`、面网格拓扑、边界分段和原生状态，与计划相符后才试填并检查实体类型、质量和预期接口。首验包含双侧共形时，两侧按同版公共面回读完整单元面和节点连接。`Non Mappable`、退化角点或侧壁网格不兼容时，回到几何、端盖或源面设计，按主流程的同机制停止规则处理。通过后按完整体块扩展。

## 8. 主线程超时或结果未知

先检查对应任务或批量子项的 `recovery`。仅在 `next_call` 与原目标和任务一致时采用其只读建议。排队或运行时在预算内等待，首次 `unknown` 用原编号和 `wait_ms=0` 核对一次。已经返回 `stop_and_verify` 时跳过继续查询，直接进入第 2 步。遇到 `verify_effects` 时先检查可能已产生的几何或网格变化。

1. 保留提交范围、绑定、备份及原 `operation_id` / `task_id`。用 `ansa_task_query` 查原任务，按实际状态查询和等待。超时只表示等待结束。`ansa_task_cancel` 对执行器已领取的原生调用不能提供中断，`cancel_pending` 仍待确认。视图任务也沿用这一恢复规则，不以 Computer Use 或重新截图代替原任务。
2. 给该实例和模型暂停新写入，保留未保存现场。等能读回时比对原任务、模型文件、切后拓扑和保护网格，再确认从哪里续做。实例需恢复时，按宿主和 ANSA 正常流程处理；涉及关闭或终止进程时先核对准确 PID、启动时间、启动参数和未保存模型，遵守当前授权。
3. 原会话不可恢复时，保留 `unknown` 及原回执。先确认原调用不会继续影响模型，再在恢复绑定的目标窗口打开最后已验收的检查点，核对数据库路径、代次和实际拓扑。需更换实例时先确认用户授权。

块组交接至少包含本刀平面与 FACE 范围、切前和切后回读、`ansa_view_capture` 的同视角证据、可恢复检查点和首验映射结论。缺少 FE 依赖的画布证据时，对应结论保留为 `incomplete`。**把多刀和默认全模型 MapBlock 拼成一个 ANSA 主线程脚本，会失去逐刀验收和阶段检查点，也会扩大原生搜索范围。** 任务仍在执行或结果未知时，未验证的几何和网格保留为 `incomplete`。
