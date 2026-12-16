# 安装与回退

适用环境：Windows、64 位 CPython 3.12、拥有有效许可证的 ANSA 2026.1.0 GUI。外部服务和 ANSA 原生桥接分别安装，并使用同一个私有 `runtime_home`。

当前版本为 `0.3.1`，下载见 [GitHub Release](https://github.com/Huangcsu/ansa-mcp-plugin/releases/tag/v0.3.1)。仓库首页提供源码安装。独立安装需同时准备同版外部 wheel 和 ANSA 原生 `.bpkg`。

## 源码开发安装

按 [README 的快速开始](../README.md#快速开始)在源码根目录创建 `.venv`。已有符合要求的项目虚拟环境可以复用。通过 `.venv/Scripts/python.exe` 安装 `packaging/requirements-runtime.lock` 中的依赖和本项目。所有使用该源码安装的 MCP 客户端，其 `command` 都应填写该 `python.exe` 的绝对路径，`args` 使用 `-m ansa_mcp_plugin` 和安装器输出的 `runtime_home`。MCP 前端以同一个 Python 启动共享后端。这些路径独立于客户端工作目录和 ANSA 安装位置。ANSA 桥接继续在 ANSA 自身的 Python 中运行。

在源码根目录验证项目解释器和依赖：

```powershell
$ansaMcpPython = (Resolve-Path -LiteralPath '.venv/Scripts/python.exe').Path
& $ansaMcpPython -m pip check
& $ansaMcpPython -I -c "import sys, mcp, ansa_mcp_plugin; print(sys.executable); print(ansa_mcp_plugin.__file__)"
```

把最后一条命令输出的解释器绝对路径填入客户端 `command`，并核对同一条命令输出的项目包路径与当前源码安装一致。需要外部 STEP 分块时，还要按[外部 STEP 分块](reference/cad-partition.md#配置)为 CadQuery/OpenCascade 配置可导入这些可选依赖的解释器。

先关闭 ANSA，并停止使用同一运行目录的 MCP 后端，再在源码根目录执行：

```powershell
.\.venv\Scripts\python.exe scripts/install_dev_plugin.py --enable
```

安装器备份现有开发入口与 default profile 的 GUI 配置，安装并启用 ANSA 端插件面板入口，同时初始化当前用户目录下的私有运行数据。

首次安装默认使用 `%USERPROFILE%/ANSA-MCP-Plugin-Runtime/development`。已有 `development.json` 时，升级沿用其中的运行目录。显式指定 `--runtime-home` 只会选择目录，不会合并旧任务库。更换目录前先核对两边的任务、备份和启动回执，保留原始数据。需要后台注册时用新目录重新生成启动脚本。

用下列命令只读核对开发入口、图标、描述文件、启用状态、源码位置和预期运行目录。返回 `ok=false` 时检查失败项。该检查不会启动 ANSA 或后端。

```powershell
$runtime = Join-Path $env:USERPROFILE 'ANSA-MCP-Plugin-Runtime/development'
.\.venv\Scripts\python.exe -B scripts/install_dev_plugin.py --check --runtime-home $runtime
```

| 安装内容 | 默认位置 |
| --- | --- |
| 插件描述 | `%USERPROFILE%/.BETA/version_26.10.000/ANSA/plugins/AnsaMcpPluginDev.ppl` |
| 入口脚本、图标与 `development.json` | 上述 `plugins/` 下的 `AnsaMcpPluginDev/` |
| 启用登记 | `%USERPROFILE%/.BETA/version_26.10.000/ANSA/profiles/default/gui/ANSA.xml` |
| 运行数据 | `%USERPROFILE%/ANSA-MCP-Plugin-Runtime/development` |

安装输出包含 `descriptor`、`entry`、`runtime_home`、`backup` 和 `registration_enabled`。使用 `--enable` 时，`registration_enabled` 为 `true`；省略该参数会登记为停用。

## 启动与选择窗口

以下适用于包含 `ansa_instance_launch` 的 Windows 源码版。外部 MCP 服务和桥接必须使用同一个私有 `runtime_home` 和配套版本。更新前先处理未决任务，旧常驻后端和已打开的窗口不会自动加载源码改动。

- **由 Agent 新开**。明确要求新开 ANSA 并指定文件。后端从当前用户的 `AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0` 查找 `ansa64.bat`。其他位置在后端设置 `ANSA_MCP_ANSA_ROOT` 指向包含该文件的目录。桥接不在同一源码树时，用 `ANSA_MCP_BRIDGE_ROOT` 指向包含 `ansa_mcp_bridge` 和 `ansa_mcp_shared` 的目录。后端须能使用 ANSA 许可。
- **自己启动并自动注册**。在仓库根目录运行以下 PowerShell 示例。先初始化私有目录，输出文件须为新文件。启动脚本只注册桥接，不打开管理器。已有自定义 TRANSL 时请保留原入口，在其启动流程中调用生成脚本，避免覆盖原配置或重复注册。

```powershell
$runtime = Join-Path $env:USERPROFILE 'ANSA-MCP-Plugin-Runtime/development'
$hook = Join-Path $runtime 'ansa_mcp_startup.py'
& .\.venv\Scripts\python.exe -B scripts/prepare_ansa_startup.py --runtime-home $runtime --output $hook
$root = Join-Path $env:LOCALAPPDATA 'Apps/BETA_CAE_Systems/ansa_2026.1.0'
& (Join-Path $root 'ansa64.bat') -translfp $hook -nolauncher --settings-profile default
```

- **普通快捷方式启动**。只安装菜单不会后台注册。使用 **default profile**，从 **Custom → Plugins → ANSA MCP Plugin → 控制面板** 启动桥接并查看操作管理器。
- **核对目标**。查询 `ansa_connection_status`，首次使用或旧目标进程已确认退出后，只有一个注册窗口且通过单模型和任务检查时自动选定。后端设置 `ANSA_MCP_AUTO_SELECT=0` 可关闭自动选择。多窗口时按模型路径和 PID 在对话中选择，也可在目标面板点击「连接此窗口」。最后用 `ansa_model_snapshot` 核对模型和 deck。详见[窗口操作契约](reference/operations.md#窗口选择与退出)。

该入口依赖当前源码目录。移动源码后，在新根目录重建 `.venv` 并安装依赖，重新运行面板安装器，再更新各客户端的 `command` 路径。通用客户端配置示例见 [README](../README.md#快速开始)。

## 操作管理器

长任务运行期间，列表和当前操作显示主线程最近报告的阶段及本阶段用时。CAD 替换导入、Batch Mesh、体网格及映射网格可显示具体原生调用和回读阶段。刷新受主线程和采样时机限制，详见[任务阶段](reference/tasks-api.md)。

每个桥接会话首次显示面板时，插件尝试把「ANSA MCP · 操作管理器」放在 **Database** 右边的标签页。点击 Database 可切回模型树。缺少停靠接口或目标标签时沿用 ANSA 的窗口布局。同一会话再次打开时不强制重排。停靠期间切换精简模式或查看诊断不会主动调整侧栏尺寸。

普通启动 ANSA 后从 **Custom → Plugins → ANSA MCP Plugin → 控制面板** 打开，无需专用快捷方式。源码新版的列表面板需要配套后端与桥接。更新前核对未决任务，旧进程不会自动载入新版。关闭面板不退出 ANSA，也不撤销桥接授权。

- 顶部核对模型、deck、窗口和 PID。精简模式隐藏操作列表和属性区，保留当前操作、异常与审批。暂停接收会暂停后续受理与排队执行，已开始的原生操作可能继续。
- 当前操作显示可用的范围和读回信息。已派发时间包含等待，不代表原生计算进度。主线程长调用期间面板可能暂停刷新。任务完成不保证工程质量合格。列表从后端最近 30 条记录中筛选本实例、会话和模型代次。列表上方始终显示当前状态。
- 从工具栏选择全部、仅读取、仅写入或需处理。显示变更也属于写入。点选历史任务后，下方属性随选择更新。选择保留到任务移出列表、切换模型或点击「跟随当前」。筛选和选行不会执行模型操作，待确认方案独立显示。
- 六面体方案只能由目标窗口「确认当前阶段」。选择「暂不确认」仅收起提议，展开可重新核对。批准状态以原方案编号的后端回读为准。
- 待确认方案附有 PNG 时，点「评审图预览」查看缩略图，点「原尺寸」滚动查看细节。再次点同一按钮收起图片。查看不提交审批，换方案、暂不确认或失去绑定时收起旧图。预览使用校验过 SHA-256 的副本，限制为 32 MiB、1600 万像素、单边 16384 像素。未附图时保留摘要。
- 选中成功的「核对关联范围」记录（`ansa_mesh_scope_read`，1–200 个 FACE 或 SHELL），点击「仅显示原选区」。系统重新核对原绑定、模型代次、范围指纹和可见集合，只传入原选实体，不扩展到关联邻居。此操作改变视图，其他类型可能联动。重复点击同一记录复用原定位任务，如需重新定位请重新读取范围。
- 选中的质量报告完整且含失败单元时，可用「仅显示失败单元」改变视图。仅适用于可核验的显式、非分页报告，最多 2000 个单元。后台重新校验绑定、模型和报告范围，沿用原生定位操作，不修复网格。结果未知时，「查询原任务」不会重新提交操作。
- 「记录」查看执行记录，「诊断」查看身份、版本、路径和错误。再次点击同一入口关闭详情。

## 面板入口未出现

- 若安装器提示找不到 default GUI 配置，先使用 ANSA 2026.1.0 的 **default profile** 启动，保存 ANSA GUI Settings 并退出，再运行安装命令。
- 确认重启的是同一 Windows 用户的 ANSA 2026.1.0，且正在使用 **default profile**。安装器只修改该 profile。
- 在 **Tools → Development → Plugins Manager** 中检查 **ANSA MCP Plugin** 的启用勾选；修改后保存 ANSA GUI Settings 并重启 ANSA。
- 若列表中没有该插件，检查安装输出的 `descriptor`、`entry` 文件及 `development.json` 是否存在，再关闭 ANSA，使用 `--enable` 重新安装。
- 若按钮存在但打开失败，查看 ANSA 控制台错误。开发配置中的源码目录必须可读；若提示旧版 ANSA MCP-Sum 正在运行，先在旧插件中停止桥接，再打开新面板。

面板出现后若后端离线，核对 MCP 客户端是否已启动服务，以及客户端与 ANSA 端的 `runtime_home` 是否一致。面板的连接按钮不会启动外部 MCP 服务。

若客户端报 `ModuleNotFoundError`，先用 `command` 指向的解释器执行上面的导入检查。源码安装应在项目的 `.venv` 中补装运行依赖，再重载该客户端。若同一 `runtime_home` 仍有旧解释器启动的共享后端，按下面的停机步骤退出旧后端后再连接。

默认模式下多个 MCP 客户端共享同一运行目录的常驻后端，关闭一个聊天不会终止它。首次启动或后台恢复期间可重试 `ansa_connection_status`；若返回 `BACKEND_BUSY`，检查是否仍有旧版或 `--direct-backend` 独占后端，等待其任务结束后关闭该客户端。无需删除 `backend.lock` 或重启 ANSA。后端真正重启后，若原 ANSA 仍在运行，从原面板恢复绑定。若已退出，按[连接状态与恢复](reference/tasks-api.md#连接状态与恢复)核对新目标，再读取快照。此前已经启动失败的客户端仍需重新连接 MCP，才能加载新代码。

升级源码或外部包前，先结束活动任务并断开各 MCP 前端，再停止共享后端。仍在查询的前端可能再次拉起后端。

```powershell
.\.venv\Scripts\python.exe -B -m ansa_mcp_plugin.backend.daemon --runtime-home '<用户私有运行目录绝对路径>' --shutdown
```

排队、执行中、等待结果确认的任务仍会阻止停机。对于已发送且结果为 `unknown` 的任务，共享后端只有在核实原执行进程已退出或 PID 已被复用后才允许停机。任务仍可用原 ID 查询，结果仍为 `unknown`。正在运行的旧版后端按其已加载的规则判断停机。

升级后重新加载客户端的 MCP 服务。旧进程继续使用启动时的参数，修改配置不会迁移已打开的连接。核对 `ansa_connection_status` 的 `frontend_revision`、`backend_revision` 和目标 `instances[].bridge_revision`，与安装检查的 `source_revision` 对照。旧版本缺字段时按未知处理。ANSA 的「诊断」也显示桥接与后端修订号。修订号用于检查组件配套关系，不能证明源码文件逐字节一致。

Windows 常驻后端通过同一用户的 WMI 进程创建接口隐藏启动，避免被 MCP 客户端的进程组随聊天一并终止；启动失败会记录到私有运行目录的 `logs/backend-startup.log`。若系统禁用 WMI 或拒绝创建进程，状态会明确报告失败；`--direct-backend` 可用于隔离诊断，但不提供跨聊天共享生命周期。

## 外部 wheel

在仓库根目录构建，先安装开发依赖：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/build_external_release.py
```

输出 `dist/v0.3.1/ansa_mcp_plugin-0.3.1-py3-none-any.whl` 和包含文件清单及 SHA256 的 manifest。构建器会先审计包边界。wheel 包含外部服务、共享包及发行元数据。

用 Python 3.12 执行安装器，安装目录必须尚不存在：

```powershell
py -3.12 scripts/install_external_release.py `
  --wheel dist/v0.3.1/ansa_mcp_plugin-0.3.1-py3-none-any.whl `
  --lock packaging/requirements-runtime.lock `
  --install-dir "$env:USERPROFILE/ANSA-MCP-Plugin-Installations/v0.3.1" `
  --runtime-home "$env:USERPROFILE/ANSA-MCP-Plugin-Runtime/v0.3.1"
```

安装器在发行安装目录内创建独立 venv、安装固定版本依赖、执行 `pip check` 并初始化私有目录。发行安装使用生成的 `mcp-config.json` 中已绑定的绝对解释器路径。下载失败时保留失败回执，不放宽依赖绕过错误。

| 生成文件 | 用途 |
| --- | --- |
| `install-manifest.json` | wheel/lock 哈希、解释器、实际版本和运行目录 |
| `launcher.py` | 启动已安装外部服务 |
| `mcp-config.json` | 按实际安装位置生成的 MCP stdio 配置 |

将生成的配置登记到 MCP 客户端。安装器不会自动修改客户端设置；同一运行目录只允许一个活动后端。

## ANSA 原生包

从同一源码暂存桥接包、共享包、入口和许可：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/stage_native_release.py `
  --output-dir build/native-0.3.1
```

输出目录必须不存在。脚本按显式源码清单复制并生成 SHA256 清单，随后由 ANSA 官方 Packager 根据暂存的 `.ppl` 构建 `.bpkg`，再通过官方 Installer 安装。脚本本身不生成 `.bpkg`。

Windows Packager 如需已验证的 GBK 文本兼容副本，可在新的目录生成：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/stage_native_packager_compat.py `
  --source-dir build/native-0.3.1 `
  --output-dir build/native-0.3.1-packager
```

兼容过程保留源文件，记录逐文件哈希和编码转换；不能把普通 ZIP 改名为 `.bpkg`。官方 Packager/Installer 的具体界面及参数以用户安装版本附带的帮助为准。

正式入口从 ANSA 进程环境变量 `ANSA_MCP_PLUGIN_CONFIG` 指定的绝对 JSON 路径读取配置。可指向外部安装生成的 `install-manifest.json`，复用其中的 `runtime_home`。未设置时读取用户目录的 `.ansa-mcp-plugin/installation.json`。环境变量须在启动 ANSA 前设置，例如：

```powershell
$env:ANSA_MCP_PLUGIN_CONFIG = Join-Path $env:USERPROFILE 'ANSA-MCP-Plugin-Installations/v0.3.1/install-manifest.json'
```

通过官方 Installer 安装配套 `.bpkg` 后，在 **Tools → Development → Plugins Manager** 中确认 **ANSA MCP Plugin** 已启用；若更改启用状态，保存 ANSA GUI Settings 并重启。随后从 **Custom → Plugins → ANSA MCP Plugin → Control Panel** 打开面板。首次点击时读取上述配置并启动桥接。当前源码按[窗口选择规则](#启动与选择窗口)确认目标，旧发行版按面板提示连接。最后通过连接状态和模型快照核对活动目标。

## 验证与回退

先核对来源安装版本或源码提交、ANSA 版本和客户端实际选择的 `--tool-profile`，再将客户端发现的工具集合与该版本及 profile 的公开清单逐项比较，不能使用历史固定数量作为通用安装验收。至少确认连接状态工具、模型快照工具、面板绑定和模型快照可用。完整独立安装验证还包括明确范围的模型读写、幂等、保存重开、独立回读和所属窗口画布；验收记录须分别写明 ANSA 版本、安装版本或提交以及工具组，见[验证范围](acceptance.md)。

新版本采用新目录安装。切换前等待旧任务结束并停止旧后端，将客户端指向新安装，再从 ANSA 面板重新绑定。回退时恢复旧客户端配置及其配套原生包和运行目录。

不要让新旧后端同时使用同一运行目录，也不要直接替换运行中的数据库或令牌。安装失败时保留失败回执，修复后使用新的安装目录。
