---
name: ansa-partition-review
description: >-
  为 ANSA 复杂六面体网格生成可供用户确认的几何分块评审图。用于需要确认切面、扫掠方向、保护范围或公共面接续取舍，以及用户要求输出部件划分图、分块示意图或关键剖面时。使用 OpenCascade 实际试切 STEP 或已绑定 ANSA 的真实几何证据制作同版图和块组计划，按评审要求确认后交给首组试划。
---

# ANSA 几何分块评审图

交付 **一张可打开的分块评审 PNG** 和对应修订的 `plan.yaml`。图上要看得出切在哪里、为什么在那里切、哪个公共面决定接续，以及确认后先试哪些块。

## 1. 确定评审范围和输入

- 按[复杂分块判据](../complex-hex-meshing/SKILL.md#复杂分块判据)检查切面、扫掠和接口是否有实质取舍。需评审的方案核对同一修订的确认。选第一批试划范围时，按[首验问题与最小块组规则](../complex-hex-meshing/SKILL.md#确定首验问题和最小关联块组)框出实际需要参加试划的块。只作为固定输入的组外接口另行标注。
- 收集原始几何、选定候选、同范围体块和公共面清单、计划修订、拟定扫掠方向和首验块组。未划网格但只有 ANSA 模型时，先[导出源 STEP](../ansa-view-and-partition/SKILL.md#准备未划网格几何的源-step)。用 STEP 制作评审图时，先按[共享拓扑回读步骤](../ansa-view-and-partition/SKILL.md#比较候选并发布拟实施的分块)核对选定文件及其 SHA-256。已有部分 FE 或受保护接口时按[当前窗口取证](../ansa-view-and-partition/references/capture-view.md)采集真实视图并配套原生回读，在已授权范围内备份后原位试切。

## 2. 按教程出图

### 用 MCP 导出回执接续

1. 对已通过预览的同版方案，在 `ansa_cad_partition(action="export")` 增加 `prepare_review=true`。从 `artifacts` 按 `kind` 取 `partitioned_step`、`review_plan_draft`、`export_receipt`。缺文件先看 `warnings`，不能拿其他版本补齐。无需复制工具输出或翻阅内部制作目录。
2. 编辑返回的 `*.plan.yaml`，它使用合法的 JSON 语法。按当前修订设 `plan_revision`，根据重心、体积与实际几何填写每个块的 `label`。在 `review` 填写 `title`、`question`、`reason`、`camera`、`section`、`first_trial` 和 `key_interfaces`，为首验块填 `sweep_direction`。对照[字段示例](references/drawing-and-export.md#用模板直接生成-step-评审图)。保留原文件引用、CAD 指纹和块对。已有工程计划时只合入相符字段，保留约束、分段与保护范围。
3. 从仓库根目录用装有 CadQuery、VTK、Pillow、PyYAML 的外部 Python 运行下例。把目录和文件名替换为本次输出。仅换模评审使用 `--backup-path`，指向尚不存在的绝对路径。

~~~powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
$D = (Resolve-Path 'runtime/my-review').Path
& .venv/Scripts/python.exe -B skills/ansa-partition-review/scripts/render_partition_review.py --plan "$D/part.plan.yaml" --output "$D/review.png" --backup-path "$D/before.ansa"
~~~

4. 脚本重读 STEP 和回执，成功后输出 PNG。有 `--backup-path` 时标准输出为 `switch` 的完整 `review` 对象，包含 YAML、PNG 和 CAD 计划各自的指纹。它不会创建备份、提交审批或操作 ANSA。打开图核对后，连同当前绑定和模型代次交给 `ansa_hex_workflow(action="propose", review=...)`。按第 3 节等待面板确认。若修改计划，用新图名重新渲染，旧指纹不可复用。

### 其他输入方式

- **STEP 分块**：按[可运行模板](references/drawing-and-export.md#用模板直接生成-step-评审图)写同版 `plan.yaml` 并运行 `render_partition_review.py`。单块首验若无关键接口，使用空的 `key_interfaces`。外部导出使用[独立回执](references/drawing-and-export.md#外部脚本导出的-step)。模板核对实际 STEP 与回执，再出切前／切后装配、剖面和首验局部四联 PNG。打开成图核对几何、接缝和标签。
- **原位试切**：用绑定 ANSA 窗口的真实视图和原生回读，按[分块图绘制与导出教程](references/drawing-and-export.md#1-准备同版几何和清单)做同版图。实际分割边用实线，待验证的切线用虚线并标「拟切」。逐块拼图可以作为附图。

## 3. 交图、确认、接续

1. 展示或链接最终 PNG，随图说明要确认的切面或公共面、选法保留的几何，以及确认后首验的块组。按[块组交接](../complex-hex-meshing/references/block-group-handoff.md)关联图、同版 `plan.yaml`、候选 STEP 及回读记录。只有计划切线、缺关键剖面或缺真实分块证据时，注明缺项并保持评审未完成。
2. 当前修订待确认时，停在方案评审。需要同窗导入时，随图明确列出备份当前模型、新建空模型和拟导入的 STEP，由用户一次确认实施范围。记录确认的修订和范围，按[同窗口导入步骤](../ansa-view-and-partition/SKILL.md#3-在同一窗口导入试切-step)接续，完成[首验写入检查](../complex-hex-meshing/references/block-group-handoff.md#首验写入检查)后按正式目标尺寸首验。发现切面或接口需要实质调整时，更新受影响块和公共面，以新修订重新出图并确认。
