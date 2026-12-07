---
name: ansa-view-and-partition
description: >-
  复杂六面体网格划分的几何切分与 ANSA 实景取证子技能。用于比较候选切面，在干净单实体 STEP 上用 CadQuery/OpenCascade 真试切和导出，在已绑定 ANSA 模型中逐刀切分、核对切后拓扑、试做显式单块 MapBlock，以及处理 ANSA 主线程超时或任务状态未知。可由 complex-hex-meshing 调用，也可单独用来评审截图和分块方案。CadQuery/OCP STEP partition, ANSA canvas evidence, and single-block mapping trial.
---

# 几何切分与 ANSA 实景取证

在复杂六面体流程中交付能继续做面网格的分块检查点。先按 **选择文件级 STEP 或 ANSA 内切分 → 绑定与取证 → 比较切面 → 副本试切与回读 → 复杂方案评审 → 单块试映射** 组织工作。文件级导出后在隔离的 ANSA 模型中回读。ANSA 内每刀切分及首次试映射各用独立任务，中间留独立回读。评审任务做到已验证的候选切面和待查项，模型写入随用户任务范围确定。

## 1. 确认工作基线

1. 先查宿主实际 MCP 工具清单并确定路线。干净单 solid STEP 的文件级 preview/export 不要求 ANSA 已绑定，按第 2 节执行。需要读取或修改 ANSA 模型时，调用 `ansa_connection_status`，拿到 `active_target` 后调用 `ansa_model_snapshot`，比对窗口、数据库路径、版本、deck 和模型代次。`status=ready` 且 `active_target=null` 时，先让目标窗口通过插件面板绑定。工具缺失时检查当前前端和工具组；需要同时切分和试映射时可使用 `full`，以重连后的实际清单为准。
2. 用 `ansa_model_summary` 记录全局基线。按位置、孔径或局部范围定位实际 FACE，读取 FACE/CONS/HOT POINT 拓扑、端点、曲面参数及已有 FE。可按需用 `ansa_geometry_select`、`ansa_model_inspect(action="face_properties")`、`ansa_geometry_features`、`ansa_mesh_faces`、`ansa_mesh_scope_read`。已有 VOLUME 再按块读取归属和 `ansa_mesh_map_block_inspect`。
3. 续做时先核对原任务与最后一个已验收检查点。出现 `running`、`unknown`、`recovery_required` 或可能已落写的失败，先走第 7 节，再决定是否允许写入。

## 2. 选择文件级 STEP 或 ANSA 内切分

1. 对干净、单有效 solid 的 STEP，优先用独立文件工具 `ansa_cad_partition` 比较几何切分。它不依赖已绑定的 ANSA 模型，也不替代 ANSA 内的 `ansa_geometry_partition_plan/apply`。若 STEP 含多个 solid、来源不确定或已有验收 FE，改用限定模型范围的 ANSA 路线。
2. 候选切面、切割顺序、最终端面和网格流向由 Agent 根据工程轮廓决定，`ansa_cad_partition` 只执行并报告试切结果。平面切用 `kind="plane"`，明确给出 `origin` 和非零 `normal`。需要限定在其他区域内的切面用 `kind="sheet"`，在 `corners` 中给出四个有序共面角点。可能穿透其他区域时优先使用有限 `sheet`，只有整段平面截面确实需要时才使用 `plane`。
3. 对每个实质不同的候选计划调用 `action="preview"`，传入 `source_path` 和完整、有序的 `cuts`。preview 会在副本上实际试切，返回报告和 `plan_sha256`。比较报告中的实际实体、面、公共面、失败或退化结果，并检查切面是否完整分割目标、是否有非预期穿透、短边、薄片、开口和未纳入的剩余体。预览不止做静态参数检查。
4. 选定候选后调用 `action="export"`，复用源文件、切面和容差，把预览返回的 `plan_sha256` 传为 `expected_plan_sha256`，并给出新 `output_path`。OpenCascade 重读 STEP 并检查公共面。复杂方案用该候选 STEP 制作[分块评审图](../complex-hex-meshing/references/partition-review.md)，确认后按同版继续。可用[独立 Gmsh 试划](../complex-hex-meshing/references/gmsh-trial.md)检查关键块。导入隔离的 ANSA 模型后，独立核对公共面、端盖和待建体块范围，再开展面网格和 MapBlock。
5. 已有验收 FE、冻结或已播种的公共面，以及局部重划和返工，沿现有 ANSA 的显式范围、保护、备份和回读操作执行。不要为了切分而把整件重建为 STEP，以免丢失已验收网格和关联关系。

`ansa_cad_partition` 使用外部 CadQuery/OpenCascade Python。部署侧通过 `ANSA_MCP_CAD_PYTHON` 或服务启动参数 `--cad-python` 指定解释器；不可用或缺少 CadQuery/OCP 时，报告配置阻塞及宿主实际错误，不把依赖安装到 ANSA 内嵌 Python，也不改走未经试切的几何假设。

## 3. 取得真正的画面

- 先看整件等轴测，再看目标局部正视或剖面。斜孔增加垂直孔轴的视图和孔出口或厚度变化处剖面。标清观察方向、剖切位置、单位、目标块和相邻保护区。切前和切后保留同方向的关键视图。
- 优先取已绑定 ANSA 窗口的图。按需要在 GUI 中调整视角或剖面。可用时通过 `visibility_snapshot` 和 `entity_visibility` 按显式 FACE/SHELL 控制显示，后者需要新鲜的可见范围，按实际 schema 调用。截图脚本只捕获当前画布，见[获取当前视图](references/capture-view.md)。确保宿主实际打开或收到像素图，再据图判断局部网格流和几何形状。
- `ansa_model_snapshot` 用于取得模型上下文。画面需与同范围原生回读交叉验证。遮挡、重合曲线或外部重建图只能提供对应的视觉线索，坐标、端面归属和实际共拓扑由模型确认。仅能读数或看用户截图时，标记缺少的视图，并保留受此影响的判断。

## 4. 定义一刀及其验收条件

1. 根据真实轮廓、孔轴、壁厚、切接位置和现有公共面，定核心块、必要邻块和第一刀。记录 `plane.origin`、`plane.normal`、显式目标 FACE、保护面、预计切开边链及接口两侧归属。对称性以几何变换对应核对，单凭相等面积不决定减半。
2. 当切面位置不明确时，比较能改变过渡空间、端面对应或后续分块的候选。优先在稳定直段形成易接续的平面，核对切面确实穿过预期面，并检查是否与孔壁相切或沿已有 seam 重叠。查看交线是否在退化点汇聚，切后是否会留下短边、尖薄面或开口。斜孔同时检查孔轴法向截面和实际出口轮廓，圆截面与斜面上的椭圆出口分别处理。多个切面汇聚时，检查实际边长、夹角和闭环。
3. 保存当前 `plan.yaml` 修订，记录本刀预期变化和保留对象。写前准备新的可恢复 `.ansa` 备份，核对关联的已验收网格、冻结面和工程边界。工具只接受限定 CAD 时，先切不碰已验收边界的一刀。涉及共用边界修改时，先界定影响双方的块组。

## 5. 一刀一提交，逐刀验收

1. ANSA 内切分优先用 `ansa_geometry_partition_plan`。当前公开路径针对 NASTRAN 同一 Part、同一 PSHELL 的显式、未划网格且未冻结的 FACE。核对平面、保护范围和 `produce_plane_faces`。生成平面面片用于需要的切面边界，静态计划只提供前置检查，不执行 `ansa_cad_partition.preview` 那样的副本真试切。
2. 用本刀的 `plan_sha256`、新备份路径、实时绑定和独立 `operation_id` 提交 `ansa_geometry_partition_apply`。契约不覆盖时，先核对同版本原生支持。授权脚本每次只对显式实体列表调用一次切分，如对 CAD FACE 使用 `base.FacesPlaneCut`，并绑定同一上下文、备份和保护范围。真正需要多体实体布尔分割时，核对可用 CAD 能力，在独立副本上验证公共面和体域，再由支持的路径导入 ANSA。
3. 每刀后重新定位 FACE、CONS 和关联 FE。检查实际切线与闭环、预期共用边和面归属、短边及最窄剩余区域、组外 CAD 与已有节点/单元。预期得到完整体域时核对有无开口、重叠和细长余块。需要粘合或重建拓扑时，显式限定受影响实体，另起任务并复核归属。
4. 用独立回读与同视角图片更新 `acceptance.yaml`。有新增 CONS 或切分成功回执时，继续核对几何与保护范围。通过后保留能恢复的稳定检查点，以新拓扑重新定位并计划下一刀。出现短边、薄片或公共面歧义时，回到最后通过的切分，修改切面位置、方向或顺序。

## 6. 先试一个闭合块

- 复杂新分块或实质改变相邻块接口的方案，按[复杂分块方案评审](../complex-hex-meshing/references/partition-review.md)核对当前修订已确认，再提交首次试映射。
- 手工解析首块完整边界及必要相邻接口，写明源面组、目标面组、侧面组和层数方向。六个逻辑侧面可能由多张 FACE 组成。核对端面与侧边链对应、公共边分段、预期 Quad/Mixed 拓扑和组外保护。
- 适用时对**这一个块**使用 `ansa_mesh_map_block_prepare` 的 plan/apply。该公开入口的六面直扫域门禁按真实 schema 执行。复杂端盖需显式指定时，先核对已有 VOLUME 的 caps 操作或同版本原生显式端盖能力。在已授权且有隔离副本的原生试验中，`mesh.MapBlock` 必须传经回读确认的单块完整面集。禁止省略 `macros`、传空集合或传整个复杂模型。切刀循环与 MapBlock 准备／填充分别提交。
- 先读准备结果。逐项核对实际 VOLUME、`master/slave/round`、面网格拓扑、边界分段和原生状态。`Ready to Mesh` 之外还要确认与计划相符。通过后才试填并检查实际实体类型、质量和预期接口。下一批按完整体块扩展。`Non Mappable`、退化角点或侧壁网格不兼容时，回到几何、端盖或源面设计；按主流程的同机制停止规则处理。

## 7. 主线程超时或结果未知

1. 保留提交范围、绑定、备份及原 `operation_id` / `task_id`。用 `ansa_task_query` 查原任务，按实际状态查询和等待。超时只表示等待结束。`ansa_task_cancel` 对执行器已领取的原生调用不能提供中断，`cancel_pending` 仍待确认。
2. 给该实例和模型暂停新写入，保留未保存现场。等能读回时比对原任务、模型文件、切后拓扑和保护网格，再确认从哪里续做。实例需恢复时，按宿主和 ANSA 正常流程处理；涉及关闭或终止进程时先核对准确 PID、启动时间、启动参数和未保存模型，遵守当前授权。
3. 原会话不可恢复时，保留 `unknown` 的历史记录，在确认原调用不会继续影响模型后，核对并开启最后已验收的检查点。重新绑定、核对数据库路径及代次、独立回读并形成新计划。禁止换键重放原请求或以改日志状态代替回读。

块组交接至少包含本刀平面与 FACE 范围、切前和切后回读、同视角证据、可恢复检查点和首块映射结论。**把多刀和默认全模型 MapBlock 拼成一个 ANSA 主线程脚本，会失去逐刀验收和阶段检查点，也会扩大原生搜索范围。** 任务仍在执行或结果未知时，未验证的几何和网格保留为 `incomplete`。
