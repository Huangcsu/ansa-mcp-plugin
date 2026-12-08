# ANSA 前处理工作流速查

以下工具名用于按能力查找。调用时采用当前宿主实际公开的名称、参数、deck 和范围。可从已加载的专项 Skill 获取更详细的工程步骤。

## 几何诊断与清理

1. 用 `ansa_geometry_select` 或显式范围查询定位面。按缺陷选 `ansa_model_inspect(action="geometry_check")`、`ansa_geometry_features`、`ansa_model_features_status` 或 `ansa_model_features_list`，区分 CAD 边界问题、可简化特征和既有网格问题。需要运行原生 Feature 识别时，将其作为写入操作准备。
2. 需要修改时，先列出候选、受影响邻域和需保留的孔、配合面、连接与边界。已明确要删除的独立面用 `ansa_geometry_preview` 取得现状和删除条件，在契约适用时调用 `ansa_geometry_delete`。要简化明确允许的内部圆孔时，按 `ansa_hole_fill` 的识别、阈值、计划和写入范围处理。指定平面切分先用 `ansa_geometry_partition_plan`，满足前提后调用 `ansa_geometry_partition_apply`。处理一般缝隙、短边或曲面相交前，核对是否有适用于该缺陷的原生操作。
3. 回读目标和相邻拓扑，检查原保护范围和下游网格所需的 CAD 边界。清理与划网格都获授权时，再按最终网格类型进入相应阶段。

## 壳网格初划

1. 确认是常规初次壳网格，定位范围并核对已有 FE、模型单位、目标尺寸、单元类型与特征处理。对满足当前前提的整 Part，用 `ansa_batchmesh_shell` 先 `plan` 再 `apply`。
2. 要复用指定的 Batch Session 或设置特定 Feature Treatment 时，根据任务使用 `ansa_batchmesh_session_create`、`ansa_batchmesh_session`、`ansa_feature_treatment` 和 `ansa_batchmesh_run`。局部 FACE 或 Macro 的请求先核对公开 Session 的作用范围，按用户要求保留局部范围。
3. 回读目标 FACE 覆盖、单元类型与尺寸，检查约定的质量。若最终目标是结构化体网格，先用其工作流协调源面、公共边和种子，再选匹配的面网格方法。

### Feature 与 Batch Session

1. 用 `ansa_model_features_status` 查识别状态，再用 `ansa_model_features_list` 确认目标 Part、Feature 和直接 FACE。需要核对网格后的 Feature 归属时，在清单查询中指定 `include_contents=true`，读取 `cad_contents` 与已验证的 `attached_fe`。单元形状、连接和质量另行回读。
2. 同类特征共用的过滤条件和规则顺序用 `ansa_batchmesh_session` 管理。按工具契约读取规则、Treatment 及引用关系。只给某个特征覆盖规则时，用当前类型支持的 `ansa_feature_treatment`，保存提交与回读状态。
3. 执行前核对 Session 实际 Part 归属、已有网格处理、周界保护和拓扑变更授权。用 `ansa_batchmesh_run` 计划和执行，按目标 Part 和受影响邻接范围核对保护。配置回读、原生运行回执和实际孔周节点、环带连接或圆角行数分别记录；工程质量按用户准则验收。

## 已有壳网格重划

1. 用 `ansa_mesh_faces` 或适用的 `ansa_mesh_scope_read` 回读目标、完整 Macro、相邻面、周界及冻结状态。把支承面、公共节点、已有特征网格与连接作为保护条件。
2. 使用 `ansa_mesh_surface_remesh`。保持现有周界与分段时选 `remesh_existing`；明确需要按目标长度改周界并重铺时选 `remesh_by_length`。两种模式分别核对 deck、已有网格、范围和备份要求。需要变更共享周界时，先核对连带受影响的面和约束。
3. 回读尺寸、覆盖、周界、邻面及范围外保持，再检查约定的质量。仅局部质量异常时，可先按质量流程定位原因，选择已有局部修复或重划路径。

## 结构化体网格

对复杂几何的设计、试划、续划或返工，按 Skill 名 `complex-hex-meshing` 加载专项流程。用宿主的技能发现或文件读取能力定位该 Skill。若工作区有共同发行的 `skills/` 目录，可直接读取其中的 `complex-hex-meshing/SKILL.md`。专项 Skill 暂不可读时，用下列通用步骤做初步方案和已有能力检查。

1. 核对对称性、几何约束和允许的单元类型。先规划整件体块及公共面，再选包含必要邻域的最小核心块组试划。续划先核对块组计划、验收记录和模型检查点。
2. 根据模型状态选择入口。六面 CAD 或明确矩形组合分别核对 `ansa_mesh_map_block_prepare` 或 `ansa_mesh_map_blocks_prepare`。现有 MapBlock 先用 `ansa_mesh_map_block_inspect` 读取端盖、侧面、分段和状态。需调整时核对 `ansa_mesh_map_block_caps` 的前提，就绪后用 `ansa_mesh_map_block_fill`。有明确源面、方向、距离和层数时核对 `ansa_mesh_sweep`。已有兼容面边界时核对当前 deck 对 `ansa_mesh_cad_map` 或 `ansa_mesh_hex_map` 的支持。
3. 协调共形公共面、源面和侧壁后再冻结或填充。先验证核心，再按完整体块向外推进。每组检查实际单元类型、双侧单元面连接、几何覆盖与质量，并留下能接续的检查点和未完成项。

## 指定类型的体网格

确认用户需要的单元类型、封闭体范围、材料／属性和边界网格。如果只说「体网格」而类型会影响结果，先根据上下文或用户意图确定。对明确要求四面体且满足当前受限盒体契约的模型，可用 `ansa_mesh_volume` 执行其原生 TETRA RAPID 路径。其他几何或指定生成器按当前支持范围核对，回读实际类型、归属、覆盖和质量。

## 网格质量

1. 用 `ansa_mesh_quality_report` 按目标范围、分析类型和适用准则生成报告。需要查详细条目时用 `ansa_mesh_quality_page`，需要在 ANSA 定位时用 `ansa_mesh_quality_locate`。锐边、自由节点、组间相交和结构化接口分别核对 `ansa_mesh_check`、`ansa_check_run`、`ansa_mesh_intersections`、`ansa_mesh_interface_audit` 的适用范围。
2. 按失败位置和原因选择修复。有明确的局部改进空间且具备授权时，核对 `ansa_mesh_quality_repair` 或已有壳网格重划操作。共享接口或网格流向失配时，返回对应的分块、源面和界面设计步骤。
3. 复用同范围和同准则比较前后结果，汇报失败与未知项。结构化体网格还需回读实际接口与覆盖。
