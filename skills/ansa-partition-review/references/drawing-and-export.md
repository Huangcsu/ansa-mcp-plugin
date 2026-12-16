# 分块图绘制与导出教程

以下步骤从原始几何和候选分块开始，到发出一张可核对的 PNG 结束。示例文件名使用 `r1`，实际采用 `plan.yaml` 的修订号。

## 用模板直接生成 STEP 评审图

使用已能运行本库 `ansa_mcp_plugin` 与 CadQuery/OCP 的 Python。在此环境另备 VTK、Pillow 和 PyYAML。模板离线渲染，使用本机中文字体。Windows 自动寻找微软雅黑，其他环境可用 `--font` 指定支持中文的 TTF、TTC 或 OTF。VTK 需要可用的 OpenGL 离屏渲染后端。

从仓库根目录运行。第一条命令用合成通孔座生成真实试切及导出回执，第二条命令直接出图。处理实际模型时，把 `--plan` 和 `--output` 换成任务路径，略过生成样例的步骤。输出使用新文件名。

成图见[通孔收窄座评审样图](../assets/partition-review-example.png)。源 STEP 与分块 STEP 可以随计划移交到其他目录，模板按实际文件的 SHA-256 核对回执中的产物身份。

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -B skills/ansa-partition-review/scripts/make_review_example.py --directory runtime/review-template-example
.\.venv\Scripts\python.exe -B skills/ansa-partition-review/scripts/render_partition_review.py --plan runtime/review-template-example/plan.yaml --output runtime/review-template-example/partition-review-r1.png
```

在现有 `plan.yaml` 补下列字段。示例截取两个块和一个接口，分别按工程名称关联 CAD 导出回执的编号。实际 `blocks` 要覆盖导出文件中的各块。一个接口号表示所列两块之间经回读的公共面及其面片。`interfaces` 必须覆盖全部实际相邻块对，`key_interfaces` 仅筛选重点展示的接口。把 `<export-plan-sha256>` 换成选择该版切面时的 `plan_sha256`。三处路径可相对于 `plan.yaml`，也可用绝对路径。

```yaml
plan_revision: 1
blocks:
  - {block_id: B01, cad_block_id: 1, label: 孔座, sweep_direction: [0, 0, 1]}
  - {block_id: B02, cad_block_id: 2, label: 收窄段, sweep_direction: [0, 0, 1]}
interfaces:
  - {interface_id: IF-01, blocks: [B01, B02]}
review:
  title: 通孔收窄座
  question: 请确认孔外侧的 IF-01 交接位置及两侧穿厚分段。
  reason: 保留完整孔环，收窄段在孔周环外接续。
  source_step: source.step
  partition_step: partition.step
  export_receipt: cad-export.json
  plan_sha256: <export-plan-sha256>
  first_trial: [B01, B02]
  key_interfaces: [IF-01]
  camera: [3, -5, 4]
  section: {label: A-A, origin: [0, 0, 0], normal: [0, -1, 0], u: [1, 0, 0]}
```

1. 保存 `ansa_cad_partition(action="export")` 的完整结构化回执为 JSON，保留 `data` 和 `artifacts`。外部脚本导出的文件采用下节的独立回执。模板核对试切指纹、源和分块 STEP 的 SHA-256，重读体块与公共面，并按位置、体积和面归属对齐块号。回执与文件不合、公共拓扑失败时停止出评审图。
2. 首验块填写拟定扫掠方向。选择穿过首验区域和关键接口的剖面。实际几何上的剖切迹线随原始和切后主图显示，关键接口在等比例剖面中高亮。单块首验只需验证块内特征时，令 `first_trial: [B01]` 且 `key_interfaces: []`，选择穿过该块内部的剖面。保留整件已有的 `interfaces`；只有实际只有一个闭合体块且无公共面时才填 `interfaces: []`。
3. 打开整版 PNG，核对真实孔槽、相机尺度、两侧块号及拟定扫掠方向。图内附方案修订、首验范围和待确认问题，PNG 元数据保留两份 STEP、评审计划文件及试切的指纹。之后按[交图并记录确认](#6-交图并记录确认)接续。

该模板用于经验证的 STEP 分块。原位切分和需要保留既有 FE 的项目沿用后文的 ANSA 原生证据步骤。

### 外部脚本导出的 STEP

1. 从独立的 CAD 回读进程读取最终文件和同版源文件。记录源闭合体的边、面、外形和体积，按全局拓扑身份记录分块体的每张面归属。公共面的两个使用方必须能定位到不同的闭合块。独立统计实际产物的外表面、公共面以及各块体积，与原试切报告比较。
2. 将结果写入一个 JSON，在 `review.export_receipt` 引用它。`receipt_contract` 填 `ansa.partition_review.step_receipt.v1`。下表中的 `plan.plan_sha256` 是 CAD 选定候选的指纹，对应 YAML 中的 `review.plan_sha256`。

| 字段 | 填写实测值 |
| --- | --- |
| `producer` | `kind: external_script`、脚本 `name`、`version`、`implementation_sha256` |
| `plan` | `revision`、`plan_sha256`、`source_sha256`、`length_unit: mm`、`relative_volume_tolerance` |
| `artifacts` | `kind: partitioned_step` 和实际分块文件的 `sha256` |
| `data` | `source_volume_mm3`、`partition_volume_mm3`、`block_count`、`shared_face_count`、`blocks`、`interfaces`。每块填 `block_id`、`volume_mm3`、`center_mm`、`bounds_mm`、`face_count`，每张公共面填两侧 `blocks`、`area_mm2`、`surface_type` |
| `independent_verification` | `method`、`verifier`，以及下列四组实测结果 |
| `source_shape` | `solid_count`、`face_count`、`edge_count`、`bounds_mm`、`volume_mm3`、`surface_area_mm2` |
| `source_boundary` | `source_faces`、`exterior_faces`、`source_surface_area_mm2`、`exterior_surface_area_mm2`、`source_surface_area_by_type_mm2`、`exterior_surface_area_by_type_mm2`、`max_source_face_relative_area_delta` |
| `ownership` | `block_count`、`block_face_uses`、`distinct_face_count`、`external_face_count`、`shared_face_count`、`shared_face_uses`。总使用次数为外表面数量加公共面使用次数，共有面的使用次数恰为数量的两倍 |
| `step_readback` | `block_count`、`shared_face_count`、`shared_topology_verified`、`sum_absolute_block_volume_delta_mm3`、`block_volume_budget_mm3`。体积预算用各块体积总和乘计划相对容差 |

3. 用同一条 `render_partition_review.py` 命令生成 PNG。模板独立核对实际文件哈希、体块、公共面归属和源外表面积，并用体积交集检查源几何覆盖与块间重叠。回读无法满足时保留证据缺口，暂停出评审图和提交换模。需要同窗导入时，把源 STEP 路径也交给换模提议的 `source_step_path`。

## 1. 准备同版几何和清单

1. 在当前任务目录建一个评审修订目录。记录源几何路径、单位、目标范围、要保留的孔槽与边界，以及本次想让用户决定的问题。复用已有同版文件，在原目录维护 `plan.yaml`。未划网格且几何只有 ANSA 版本时，按[源 STEP 准备步骤](../../ansa-view-and-partition/SKILL.md#准备未划网格几何的源-step)导出当前几何。
2. 对干净单实体 STEP 使用 `ansa_cad_partition(action="preview")`。核对目标区域确实被分开，确认闭合体块、体积、公共面和两侧归属，检查新增短边、小面、薄片及非预期穿透。存在几何缺陷时先修正候选。
3. 对通过的候选使用 `action="export"`。沿用同一源文件、切面和容差，传 `preview` 的 `plan_sha256` 作为 `expected_plan_sha256`，写到新的绝对 STEP 路径。确认 `step_readback.shared_topology_verified=true`，核对块数和公共面数量。外部 CAD 图直接读此文件，工作模型继续留在已绑定的 ANSA 窗口中。[STEP 分块工具契约](../../../docs/reference/cad-partition.md)
4. 已有 FE、冻结界面或已播种接口时，使用已绑定窗口的[实景截图](../../ansa-view-and-partition/references/capture-view.md)和原生几何回读。先取得切前主视图。确需授权范围内的原位试切，备份后取得同视角切后图和实际拓扑。仅有当前外形时可以交标注了「拟切」的评审草图，同时列出待试切区域。

## 2. 给体块和公共面编号

1. 在 CAD 查看器或使用 CadQuery/OpenCascade 的绘图环境分别读入原始几何和候选 STEP。按实际 solid 读取体积、重心、包围盒和邻接。把回读报告中的 `block_id` 对应到 `plan.yaml` 的块名。用**位置、体积和邻接**共同确认，STEP 重读或浏览器树序号变化时仍沿用计划块号。
2. 给每个块设置固定颜色和工程角色，例如 `B01 孔周块`、`B02 直段过渡块`。原始几何用中性灰。所有视图按同一个块号取色。
3. 给影响接续的公共面分配接口号，例如 `IF-01（B01 ↔ B02）`。按回读的邻接、位置和面覆盖定位。同一逻辑公共面由多个 CAD 面片组成时使用一个接口号，图中说明所含范围。遇到对称块或形状相同的块，定位无法唯一对应时先补视角或回读，再贴标签。

## 3. 渲染切前、切后和补充视图

1. 选能看到核心区和外围过渡的等轴测方向。用原始几何与候选几何的共同包围范围设定正投影视角、相机中心、向上方向、视野尺度和裁剪范围。固定画幅和相机参数。改变显示集合后保持这些参数，切前切后才能按图直接比较。
2. 按固定相机输出 `01-before.png`。显示原始外形、孔槽、圆角、筋和台阶。标出坐标方向和评审范围。涉及代表域，在原始图中标出对称面或周期边界。
3. 按同一相机输出 `02-partition.png`。按块着色，显示实际外轮廓和可见分割边。渲染用三角离散铺面时关闭三角边。用实际 CAD 边或截线描画分块边界。关键内部面若被遮挡，通过剖面或局部透显说明其实际位置和范围。
4. 为主视角遮住的真实出口、薄壁或背面接续输出 `03-detail.png`。选反向、底视或局部放大。在主图框出取景区域，注明新增方向或比例。若主视角和剖面已经足够，可省去此图。只有确有切面或接口取舍时才并列方案，所有候选共用比较视角和剖面位置。

## 4. 取得并画出关键剖面

1. 选一个能改变方案判断的截面。斜孔优先取垂直孔轴的截面，并用补充视角显示真实出口。相切处剖过最窄接续，厚度变化处同时显示薄厚两侧。切面与整张公共面重合、无法看清邻接时，换能横跨该界面的剖面。
2. 记录剖面编号、平面上的一点 `origin`、单位法向 `normal` 和图中水平轴 `u`。把 `u` 放在剖面内，用 `v = normal × u` 确定竖轴。先用原始几何求基准轮廓，再用同一个平面与每个相关块求真实交线。检查应出现的孔内环、外轮廓和块间连接。
3. 将交线投影到局部 `u/v` 坐标，二维坐标轴使用同一比例。在等比例剖面中按块着色或使用块号引线，保留孔和槽的空白。重合的公共面截线按接口身份合并显示。确需标注剩余壁厚、过渡长度等尺寸时，从 CAD 回读量取，统一使用模型单位。分别核对终点连接、闭合环和关键开口。
4. 在全局图绘制剖切迹线和观察箭头，使用与剖面相同的编号。输出 `04-section-A-A.png`，注明剖面位置、观察方向和单位。剖面中缺少预期的块、孔环或接缝时，回到剖切位置或检查 CAD 回读。

### CadQuery 取剖面的代码片段

在现有 CAD Python 环境使用。`solid` 是已经按上一步匹配到块号的 CadQuery 实体，`origin`、`u`、`normal` 从计划取值，`deflection` 是模型单位下的采样精度。对原始实体和相关块分别调用，保留每条线的来源。采样点用于绘图，尺寸和拓扑判断用 CAD 回读值。

```python
import cadquery as cq


def section_curves(solid, origin, u, normal, deflection):
    plane = cq.Plane(origin=origin, xDir=u, normal=normal)
    section = cq.Workplane(plane).newObject([solid]).section().val()
    for edge in section.Edges():
        points, _ = edge.sample(float(deflection))
        local_points = [plane.toLocalCoords(point) for point in points]
        curve = [(point.x, point.y) for point in local_points]
        if curve and edge.IsClosed():
            curve.append(curve[0])
        yield curve
```

用现有 CAD 渲染器输出三维底图。脚本取面时可对每个已匹配的 solid 分别调用 `solid.tessellate(tolerance)` 取得顶点与三角索引，按块送入支持深度遮挡的渲染器。剖线可以用 Matplotlib 的二维绘图按 `u/v` 坐标画出，设置等比例坐标轴后导出独立 PNG。方向、比例及工程标签按计划设置，本段代码只提取线条。

## 5. 排版、标注和导出

1. 用能控制像素画幅的现有图像或排版工具新建横向画布。默认从 `1800 × 1100 px` 起步。左上放原始几何，右上放切后全局，左下放补充视图，右下放关键剖面。切前和切后使用等大小的图框，底图等比例放置。省去补充视图时，把空间给关键剖面。原始和切后采用一致的尺度。
2. 在底图之上加标注。外轮廓与实际切边用深色实线。关键公共面加粗或半透明高亮并标接口号和两侧块名。拟切线用虚线并标「拟切」。源面至目标面用细箭头标「拟定扫掠」，用框线标首验块组。短边、薄片或不利接续用单独引线标出，标签尽量避开关键几何。
3. 页眉用 `模型名 · 几何分块评审 · r<plan_revision>`，副标题写范围、单位、同范围实测体块数和内部公共面数。公共面按实际身份计一次。编号、图例及配色在所有子图间保持一致。需要局部放大页时沿用同一编号。
4. 以 `partition-review-r<plan_revision>.png` 导出整版。打开导出的成品 PNG，在实际显示尺寸核对中文、线型、标签和尺寸能读清。还应复核同视角同尺度、剖切位置能定位回全局、公共面两侧块名准确、预期特征没有被遮住，以及实切和拟切可以辨认。

## 6. 交图并记录确认

- 向用户展示最终 PNG，并附同版 `plan.yaml` 或其关键表。列出关键块的源面、目标面和扫掠方向，以及重要公共面的两侧块、共用边链和整数段数。说明切面取舍。需要换模型时，随同版计划列出原窗口备份、New 及导入哪份 STEP，便于一次确认。
- 在验收记录引用图、候选 STEP 的 SHA-256 和试切及回读报告。写明首验块组及要验证的接口，如「请确认孔出口外侧的 `IF-01`，保留右侧直段给尺寸过渡。确认后先试 `B01` 与 `B02` 的公共面接续」。确认与同版记录对应后，按[子 Skill 的接续步骤](../SKILL.md#3-交图确认接续)进入试划。
