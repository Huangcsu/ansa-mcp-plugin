# 网格工程案例库

[16 篇深度案例及教学模型](deep-cases.md) · 直接打开 [几何关系表](features.md) 或 [分类目录](index/README.md)。一个问题通常需要对照一条方法、一篇具体零件和一个失败信号。每篇分别说明教学模型的几何回读与尚待验证的网格方案。

| 入口 | 内容 | 先看哪一页 |
|---|---|---|
| 16 篇教学案例 C | 参数化几何、接口回读、局部决策、换路条件及未知项 | [双耳侧面连接](cases/C096A.md) |
| 14 种方法 M | 基础图解、首验区域、备选切法 | [独立环带](methods/hole-bridge/card.md) 与 [共用桥](methods/M009.md) |
| 11 条诊断 F | 同一症状的候选原因、核对顺序和停止条件 | [源单元缺失](diagnostics/F010.md) |
| 2 份项目记录 A | ANSA 双块网格验收和外部 STEP 试切 | [实体验收](practice/A001.md) 与 [试切边界](practice/A002.md) |

## 安装

将整个 `mesh-case-library` 目录放入宿主的 Skills 搜索目录，保留子目录。也可解压后直接阅读。检索脚本使用 Python 3.10+ 标准库。[深度案例](deep-cases.md)另附可选的 CadQuery 教学模型生成脚本，阅读和检索不依赖 CadQuery。脚本不联网、不导入 ANSA、不连接知识库、不向模型写入。仅连接 MCP 且不能读取本地文件的客户端无法自动获得本 Skill。

## 试一次

在本目录运行。中文参数以空格分隔，英文报错用引号包住。

~~~sh
python scripts/search_cases.py --features 双孔 孔间桥 --stage 分块
python scripts/search_cases.py --problem "侧面连接不足" --stage 体网格
python scripts/search_cases.py --read F002
python scripts/search_cases.py --related C096A --kind 教学
python scripts/search_cases.py --kind 实践 --json
~~~

阶段和类别是严格条件。关键词对标题、特征和补充词作归一化匹配，优先覆盖较多关键词，再按命中字段和完整词排序。分值只供排序，不能当作置信度。默认显示前五条，`--limit` 可调整；`--read` 仅接受目录内编号。直接看 [Skill](SKILL.md) 获取选案和计划写法。

## 验证范围

C 系列以工程问题为入口。编号是稳定检索键，无须连续。模型尺寸为教学设定，分区 BREP 仅用于研究共享拓扑。网格规划图不代表已生成 FE。A 系列按对应的项目回读记录说明实测范围。详见[证据说明](transfer.md)。

## 维护

仅收录项目自建模型、独立设计的方法和自有验证结果。内部工作底稿不随库交付。

1. 每个新案例用稳定编号创建独立 Markdown。教学记录用 C，项目实测用 A，方法用 M，诊断用 F。写明设计参数、实际检查范围和未确认项。返工必须有新的可观察信号，未知任务先查原回执。图用相对路径和有分发权的素材。
2. 在 [catalog.json](index/catalog.json) 新增一条。字段包括唯一 `id`、`title`、`kind`、相对 `path`、`features`、`stages`、有序 `related` 和用于检索的 `terms`。阶段使用对称、分块、面网格、体网格、接口、质量。关联条目用于比较，不能据此推断原例采用了该方法。
3. 同步正文的关联链接。使用 `python scripts/search_cases.py --index` 输出 UTF-8 Markdown，保存到 `index/README.md`。检查新增编号、设计依据和相对路径，使用一个典型问题核对命中结果。按实际内容更新本页规模。
4. 独立分发时保留全部目录以及项目许可证。无需数据库导出或额外运行服务。
