# 复杂几何六面体网格案例卡

[离线检索](../../mesh-case-library/SKILL.md) · [按几何关系选案](../../mesh-case-library/features.md) · [教学案例、诊断与实测](../../mesh-case-library/index/README.md)

按当前最影响划分的几何特征或接口问题选卡。每张卡给出独立的几何、分块、网格流和验收视图，可以直接用于制定当前块组的试划方案。

| 当前要决定什么 | 案例卡 |
| --- | --- |
| 圆弧、圆角或曲率突变应收进哪一块 | [曲面过渡与切面位置](../../mesh-case-library/methods/curved-transition/card.md) |
| 孔周环带和两孔之间的狭区怎样接续 | [双孔环带与孔间桥接](../../mesh-case-library/methods/hole-bridge/card.md) |
| 筋板交汇以后往哪几条支路扩展 | [分叉交界与核心块](../../mesh-case-library/methods/branch-junction/card.md) |
| 薄壁接厚壁、斜肩或变截面怎样过渡 | [厚度变化与过渡块](../../mesh-case-library/methods/thickness-transition/card.md) |
| 相邻块怎样继承同一套公共边和公共面网格 | [公共边分段与共形接口](../../mesh-case-library/methods/shared-perimeter/card.md) |
| 怎样比较源面、目标面和扫掠路径 | [端盖选择与曲线路径](../../mesh-case-library/methods/sweep-caps/card.md) |
| 映射报错或公共面失配时应该返工到哪一步 | [映射失败的分层排查](../../mesh-case-library/methods/map-failure/card.md) |
| 怎样划代表域并验收复制后的接缝 | [代表扇区与对称接缝](../../mesh-case-library/methods/symmetry-seam/card.md) |

现有八张卡采用方法示意图。实际项目的切分、实体类型、接口连通和质量按当前模型回读。完成一项可复用的实际划分后，按[案例卡编写指南](case-card-authoring.md)整理成果。
