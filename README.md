# ANSA MCP Plugin

**让 AI 调用 ANSA 原生功能，完成有限元前处理，并回读实际结果。**

[![GitHub Release v0.3.1](https://img.shields.io/badge/release-v0.3.1-315e66?style=flat-square)](https://github.com/Huangcsu/ansa-mcp-plugin/releases/tag/v0.3.1) [![Apache License 2.0](https://img.shields.io/badge/license-Apache--2.0-315e66?style=flat-square)](LICENSE)

[演示视频](#演示视频) · [核心能力](#核心能力) · [快速开始](#快速开始) · [复杂六面体工作流](#复杂六面体工作流) · [许可证](#许可证)

ANSA MCP Plugin 通过 [Model Context Protocol（MCP）](https://modelcontextprotocol.io/) 将 AI 客户端连接到本机 ANSA。你可以用自然语言指定模型范围、网格尺寸和质量准则。AI 选择并串联工具，ANSA 执行原生操作，插件核对目标模型并返回任务状态和模型数据。仓库也提供可选的 STEP 分块工具和面向复杂六面体网格的 Agent Skills。

> **v0.3.1** 的下载见 [GitHub Release](https://github.com/Huangcsu/ansa-mcp-plugin/releases/tag/v0.3.1)。下方提供源码安装步骤，支持范围见[验收记录](docs/acceptance.md)，版本变化见[更新记录](CHANGELOG.md#0312026-12-16)。

## 演示视频

展示从 AI 指令、MCP 工具调用到 ANSA 原生六面体网格划分与结果回读的过程。

<p>
  <a href="https://www.bilibili.com/video/BV1gtkCzwEGP/">
    <img src="docs/assets/ansa-mcp-demo-cover.png" alt="点击前往哔哩哔哩观看 ANSA MCP Plugin 演示" width="760">
  </a>
</p>

[在 B 站观看《ANSA-MCP-Plugin 插件分享》](https://www.bilibili.com/video/BV1gtkCzwEGP/)

## 核心能力

| 场景 | 可以完成的操作 |
| --- | --- |
| **模型与几何** | 导入和保存模型、查询 Part 与实体、识别几何特征、按位置和尺寸筛选面、按指定范围填孔或切分。 |
| **壳网格** | 用原生 Batch Mesh 初划符合条件的整 Part，配置 Session 和特征规则，重划已有壳网格，或按已定整数分段映射四边形源面。 |
| **实体网格** | 在工具支持的几何范围内执行 TETRA RAPID、MapBlock、映射和扫掠，检查块间共享节点及单元面连接。 |
| **质量检查** | 按指定准则检查壳与实体网格、定位问题单元，并在明确范围内修复。支持相交、穿透等原生检查。 |
| **任务与脚本** | 按任务或操作 ID 查询状态和执行记录，查阅本机 ANSA Python API 帮助，预检并运行脚本。 |

几何和网格流程共用 ANSA 原生操作。当前源码支持 NASTRAN、LS-DYNA、ABAQUS、ANSYS 和 OPTISTRUCT 的通用几何与网格写入。各工具支持的 deck、实体、前置条件及实际真机覆盖见[工具参考](docs/tools.md#deck-支持)和[五种 deck 验收记录](docs/acceptance.md#2026-12-09-五种常用-deck-的几何与网格)。

### ANSA 原生控制面板

在 ANSA 里打开**控制面板**，同一页即可看到操作目标、当前任务和本模型最近记录。点选列表中的任务核对范围与结果。「记录」查看执行历史，「诊断」查看版本、路径和异常。暂停接收不会打断已经开始的原生调用。具体行为见[操作管理器](docs/installation.md#操作管理器)。

<p><img src="docs/assets/ansa-control-panel.png" alt="ANSA 操作管理器的任务列表与属性详情" width="420"></p>

## 快速开始

已验证环境为 **Windows 11、ANSA 2026.1.0 GUI 和 64 位 CPython 3.12**。连接 ANSA 需要有效的 ANSA 授权，以及支持本机 MCP stdio 的客户端。基础安装使用外部 Python 服务和 ANSA 面板，两端共用安装器给出的私有 `runtime_home`。

<details>
<summary>让 AI 协助安装</summary>

```text
请按 ANSA MCP Plugin 的 README.md 和 docs/installation.md 安装。先核对本机环境和我要使用的 MCP 客户端。用项目 .venv 中的 Python 安装并启动 MCP 服务，保留客户端已有配置，并让服务和 ANSA 面板使用同一个 runtime_home。需要关闭 ANSA 时，请等我保存模型并退出。安装后只读验证 ansa_connection_status 和 ansa_model_snapshot，报告实际连接的窗口、模型和 deck。
```

</details>

### 1. 准备外部 Python 服务

在 PowerShell 中执行以下命令。也可以[下载源码 ZIP](https://github.com/Huangcsu/ansa-mcp-plugin/archive/refs/heads/main.zip)，解压后从创建虚拟环境开始。

```powershell
git clone https://github.com/Huangcsu/ansa-mcp-plugin.git
Set-Location ansa-mcp-plugin
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements-runtime.lock
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
.\.venv\Scripts\python.exe -m pip check
```

`pip check` 应报告依赖无冲突。若没有 `py`，可用 Python 3.12 的绝对路径创建虚拟环境。安装、检查和启动都直接调用 `.venv/Scripts/python.exe`。

### 2. 安装 ANSA 面板

首次安装前，用 ANSA 的 **default profile** 启动并保存一次 ANSA GUI Settings。保存模型并关闭 ANSA。已有安装时，先按[安装说明](docs/installation.md#面板入口未出现)停止使用同一运行目录的后端。然后在源码根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe scripts/install_dev_plugin.py --enable
```

首次安装默认使用 `%USERPROFILE%/ANSA-MCP-Plugin-Runtime/development`，升级时沿用已配置的运行目录。记录安装器输出的 `runtime_home`。移动源码目录后需重新运行安装器。使用 `.\.venv\Scripts\python.exe -B scripts/install_dev_plugin.py --check` 可只读核对安装状态。

### 3. 配置客户端并绑定模型

将 `ansa` 条目合并到已有 MCP 配置。替换两个占位符，分别填入项目 `.venv/Scripts/python.exe` 的绝对路径与安装器输出的 `runtime_home`。Windows 路径可使用 `/` 或转义后的 `\\`。

```json
{
  "mcpServers": {
    "ansa": {
      "command": "<ABSOLUTE_PATH_TO_VENV_PYTHON>",
      "args": [
        "-m", "ansa_mcp_plugin",
        "--runtime-home", "<ABSOLUTE_PATH_TO_PRIVATE_RUNTIME>"
      ]
    }
  }
}
```

重新加载 MCP 服务。当前源码支持直接告诉 Agent「新开 ANSA，导入指定的 IGES 文件」。自行启动 ANSA 时，可以[配置后台注册](docs/installation.md#启动与选择窗口)，也可以从 **Custom → Plugins → ANSA MCP Plugin → 控制面板** 启动桥接。首次只有一个合格窗口时自动选定，多窗口时在对话中选择。旧发行版仍按其面板提示连接。

首次验证可直接交给 AI。

> 请调用 `ansa_connection_status`，核对工具组和前端、后端、目标桥接的修订号，再使用最新目标上下文调用 `ansa_model_snapshot`。只读取当前目标进程、模型路径和 deck，并与 ANSA 控制面板核对。

默认公开 `full` 工具组。可用 `--tool-profile` 选择 `geometry`、`surface-mesh` 或 `volume-mesh`。连接排查、升级与回退见[安装说明](docs/installation.md)，工具组范围见[工具参考](docs/tools.md#工具组配置)。

## 使用示例

把目标实体、模型单位和工程参数交给 AI，便于核对执行范围与结果。

- **了解模型**。汇总当前模型的 Part、节点和单元数量，列出指定 Part 的属性归属与包围盒，全程只读。
- **初划壳网格**。模型单位为 mm。请为尚未划网格的 Part 1 用 `ansa_batchmesh_shell` 生成目标尺寸 10 mm 的 Mixed 壳网格。执行前预检并备份，完成后回读覆盖情况、单元数量和类型。
- **检查质量**。按我提供的质量准则检查指定单元，汇总失败准则和问题单元 ID，并在 ANSA 中定位。先交检查结果，网格修改另行指定。

## 复杂六面体工作流

仓库的 `skills/` 提供 [ANSA 前处理导览](skills/ansa-best-practices/SKILL.md)、[实景取证与几何切分](skills/ansa-view-and-partition/SKILL.md)、[几何分块评审图](skills/ansa-partition-review/SKILL.md)、[复杂六面体网格](skills/complex-hex-meshing/SKILL.md)和[网格工程案例库](skills/mesh-case-library/SKILL.md)。将 `skills/` 加入宿主的 Agent Skills 搜索路径，并保留各技能的配套文件。复杂几何可按以下顺序推进。

**离线查案例**　[按几何选案](skills/mesh-case-library/features.md) · [全部方法、诊断和案例](skills/mesh-case-library/index/README.md) · [安装与检索](skills/mesh-case-library/README.md)。可单独复制 `skills/mesh-case-library/`，不依赖知识库服务。例：`python skills/mesh-case-library/scripts/search_cases.py --features 双孔 孔间桥 --stage 分块`。

1. **设计分块**。未划网格时准备可核对的源 STEP。几何仅在 ANSA 中时，用 `ansa_model_export` 导出目标，再用 `ansa_cad_partition` 核对对称性、真试切和回读。已有部分网格或受保护接口时，在当前 ANSA 模型备份后受控试切。[源 STEP 准备步骤](skills/ansa-view-and-partition/SKILL.md#准备未划网格几何的源-step) · [STEP 分块契约](docs/reference/cad-partition.md)
2. **出图评审**。切面、扫掠、保护范围或相邻块接续存在实质取舍时，输出实际分块评审 PNG 和同修订计划。需要同窗口换模时随图确认备份、新建及导入范围。[复杂分块判据](skills/complex-hex-meshing/SKILL.md#复杂分块判据) · [绘制与导出教程](skills/ansa-partition-review/references/drawing-and-export.md)
3. **在已连接的 ANSA 窗口划分和验收**。需要导入分块 STEP 时，在同一窗口备份当前模型、新建空模型并用 `ansa_model_import` 导入。回读分块、端盖和接口后，按正式目标尺寸验证首验块组，再扩展并验收。最终 `.ansa` 在同一窗口保存、重开和回读。[同窗口导入步骤](skills/ansa-view-and-partition/SKILL.md#3-在同一窗口导入试切-step)

使用 STEP 分块时，给独立 Python 环境安装 CadQuery（含 OCP 依赖），并在 MCP 的 `args` 中追加 `"--cad-python", "<CAD_PYTHON_ABSOLUTE_PATH>"`。也可通过 `ANSA_MCP_CAD_PYTHON` 指定解释器，未配置时使用 MCP 自身的 Python。该工具在 `full`、`geometry` 和 `volume-mesh` 工具组提供，执行 STEP 文件操作时无需启动 ANSA。[CAD 环境配置](docs/reference/cad-partition.md#配置)

## 许可证

Copyright 2026 Huangcsu

自 v0.3.1 起，本项目自有代码、文档和案例库采用 [Apache License 2.0](LICENSE)，允许商业使用、修改和分发。再分发时请附上许可证，标明修改过的文件并保留适用的归属声明。此前已按 MIT 发布的版本仍适用其原许可。第三方材料遵循各自的许可。

常规安装无需安装 CadQuery、OCP 或 Gmsh，当前 wheel 和 `.bpkg` 的打包范围也不包含这些第三方库的代码或二进制。[发布范围](docs/releasing.md#配套产物)

| 组件 | 本项目中的用途 | 上游许可 |
| --- | --- | --- |
| CadQuery / OCP | 独立 Python 子进程中的可选 STEP 分块与对称性预检。 | Apache 2.0。[CadQuery](https://raw.githubusercontent.com/CadQuery/cadquery/master/LICENSE) · [OCP](https://raw.githubusercontent.com/CadQuery/OCP/master/LICENSE) |
| Open CASCADE Technology（OCCT） | 通过 OCP 调用的 CAD 内核。 | LGPL 2.1，附 OCCT 特别例外。[LGPL 2.1](https://github.com/Open-Cascade-SAS/OCCT/blob/master/LICENSE_LGPL_21.txt) · [特别例外](https://github.com/Open-Cascade-SAS/OCCT/blob/master/OCCT_LGPL_EXCEPTION.txt) |
| Gmsh | 明确要求的独立网格对比及离线 CAD 审计测试。 | GPL v2 或更高版本，附上游列明的特别例外。[Gmsh 许可](https://gmsh.info/doc/texinfo/gmsh.html#License) |
| ANSA | 原生操作和质量验收的宿主，由用户独立安装并授权。 | ANSA 的商业许可适用于 ANSA 软件。 |

如果以后随安装器分发上述第三方组件，或将 Gmsh 接入并随整合版本发行，应按实际文件和集成方式核对许可文本、版权通知、对应源码及适用的分发条件。[发布说明](docs/releasing.md)

## 文档与反馈

- [安装与回退](docs/installation.md) · [工具参考](docs/tools.md) · [验收记录](docs/acceptance.md)
- [架构说明](docs/architecture.md) · [开发说明](docs/development.md) · [原生能力开放路线](docs/roadmap.md)
- 欢迎在 GitHub 上报告问题。请附 ANSA 版本、deck、工具名、操作或任务 ID 和复现步骤。[提交 Issue](https://github.com/Huangcsu/ansa-mcp-plugin/issues)

作者 [Huangcsu](https://github.com/Huangcsu)。感谢早期调研参考项目 [RufengLai/ansa-api-mcp](https://github.com/RufengLai/ansa-api-mcp) 和 [QingMuNan1991/ansa-mcp-sum](https://github.com/QingMuNan1991/ansa-mcp-sum) 分享 ANSA API 检索、GUI 桥接及脚本执行实践。
