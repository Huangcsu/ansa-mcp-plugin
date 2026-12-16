# 任务与 API 工具契约

本文说明持久任务、查询恢复、日志、本机记忆、脚本和 ANSA API 查询的共同语义。ABAQUS 工具见[ABAQUS 工具契约](abaqus.md)，模型与检查工具见[通用操作](operations.md)。

## 连接状态与恢复

`ansa_connection_status` 区分共享后端不可用、桥接失败、主线程未响应和未绑定目标：

- 当前源码的 `data.tool_profile` 和 `data.frontend_revision` 由实际 MCP 前端报告，`data.backend_revision` 来自后端，`data.instances[].bridge_revision` 来自对应窗口的主线程探测。窗口的 `version` 仍为 ANSA 版本。新版前端对没有报告修订号或修订号不匹配的后端和就绪桥接返回 `warnings`，不改变目标授权或任务状态。

- 后端未就绪时返回 `status=blocked`，错误码为 `BACKEND_STARTING`、`BACKEND_BUSY`、`BACKEND_OFFLINE` 或 `BACKEND_AUTH`；`data.retryable` 表示是否适合稍后重试状态查询。认证或私有目录校验失败需先检查配置与权限。
- 后端就绪时，`data.instances[].connection_state` 为 `bound`、`unbound` 或 `unavailable`；失败实例同时返回 `failure_stage`（`connect` 或 `main_thread_probe`）与 `error`。主线程探测超时不证明 ANSA 进程断开。
- `data.connection_diagnostics` 按实例保留当前连接失败阶段、原因、次数和 `retry_in_seconds`。连接超时为2秒，认证超时为5秒，失败退避为1、2、4、8、15秒，之后上限15秒；连接恢复或实例失效后清除该记录。
- `data.tasks` 列出仍需处理的任务。`data.historical_unknown` 单列已派发、结果未知且通过 PID 与创建时间确认原执行进程已退出或 PID 被复用的记录。保留原任务编号、取消请求及幂等记录，不重新派发，也不将其视作成功、失败或已取消。用原 ID 仍可查询，继续处理原文件前须核对实际保存结果。
- `data.previous_target_exited=true` 表示失效绑定的原进程已确认退出。仅剩上述历史记录时无需恢复旧绑定，可自动选定唯一合格交互窗口。仍有未决操作、进程身份缺失、权限不足或原进程仍在时不自动交接。多个候选仍需用户选择。
- 共享后端重启会改变 `backend_id`，旧目标上下文不能继续用于新操作；原进程仍在时从所属 ANSA 面板重新绑定，然后获取模型快照。传输失败不自动重发模型请求，须用原 `operation_id` 查询任务。

## 任务回包

以下封装适用于持久模型任务；连接状态、同步快照和本机记忆等入口直接在 `data` 返回各自结果。

| 字段 | 含义 |
| --- | --- |
| `ok`、`status` | `status` 为任务状态；`failed`、`cancelled`、`expired`、`unknown` 时 `ok=false` |
| `data.result` | 处理器或执行器的业务结果；`queued`、`running` 时通常尚无终态结果 |
| `data.dispatch`、`data.cancel_pending`、`data.acked` | 投递、待取消和结果确认状态 |
| `operation_id`、`task_id` | 原操作键和持久任务 ID |
| `target`、`model` | 提交时的目标与模型上下文 |
| `error`、`warnings`、`artifacts` | 结构化错误、警告和附件 |

任务成功表示 ANSA 调用和持久化流程完成；业务问题仍由 `data.result` 中的检查、错误和完整性字段表达。

`ansa_model_summary`、`ansa_model_inspect(action="face_properties")`、`ansa_mesh_settings(action="read")` 和 `ansa_mesh_map_block_inspect` 在任务受理后默认等待最多 3000 毫秒。已完成时本次调用返回结果和原任务 ID。预算用完或暂时读不到最新状态时，按回执中的原任务 ID 查询。MCP 前端启动参数 `--short-read-wait-ms` 接受 0–10000 的整数，设为 `0` 时立即返回提交回执。等待只读取已持久化的任务状态，后台继续串行调度。模型写入按原任务异步提交。

共享后端的提交请求可能已经送达但回包丢失或无效时，返回 `status=unknown`、`error.code=TASK_UNKNOWN`，保留原 `operation_id`、目标与模型；尚未获知的 `task_id` 为 `null`。此时先用原 `operation_id` 查询并独立回读，不能视为任务被拒绝或改用新操作键重试。请求在本地校验或建连前失败、以及后端明确拒绝时，仍返回失败。

## 上下文与操作键

- `expected_target` 包含 `backend_id`、`instance_id`、`session_id` 和正整数 `generation`；`expected_model` 包含正整数 `epoch`。目标、会话或代次过期时，新写入被拒绝。
- `operation_id` 为 1–128 字符字符串。请求身份由工具名、参数、目标、模型和 `ttl_seconds` 共同组成。
- 相同 `operation_id` 和相同请求返回原任务及原结果，不因客户端超时、模型切换或后端重启而重放执行。
- 相同 `operation_id` 配不同请求会被拒绝；操作键同时被任务和本机记忆使用，不能跨写入类别复用。
- `ttl_seconds` 为严格整数 0–86400，默认 300。它限制未投递任务的排队寿命；已发送任务不会因该计时器自动撤销。
- 各工具按自己的 schema 校验参数；严格入口会拒绝未声明字段、错误原始类型和字符串形式的布尔值或数字。

## 状态与取消

| 状态 | 含义 |
| --- | --- |
| `queued` | 已持久化，尚未由执行器领取 |
| `running` | 已领取并可能正在产生模型写入 |
| `succeeded` | 执行器已持久化成功结果 |
| `failed` | 正常失败，结果或错误已持久化 |
| `cancelled` | 未领取任务已取消，或已发送任务经执行器确认未领取 |
| `expired` | 尚未发送且超过排队寿命，或目标/后端身份变化导致不能投递 |
| `unknown` | 已发送但原执行会话不可用、持久化失败或结果无法确认；不是成功，也不是可安全重放的失败 |

`ansa_task_query(task_id=..., operation_id=..., wait_ms=0)` 接受任一 ID 或一致的双键。缺少键为 `QUERY_REJECTED`，任务不存在或双键不匹配为 `TASK_NOT_FOUND`，存储或查询故障为 `QUERY_UNAVAILABLE`。默认立即查询，必要时同步原执行器 Journal。已持久化且确认的终态直接从后端任务库返回。

`wait_ms` 为 0–10000 的整数。短任务提交后可用 `ansa_task_query(task_id=..., wait_ms=5000)` 等待后台同步的结果。到期时返回任务的当前状态。收到 `unknown` 时，用默认查询按原 ID 核对，保留原任务与写入现场。等待和超时均不取消任务。

新任务回执的 `data.timing` 提供后端受理、派发和记录终态的时间戳及可计算的毫秒耗时，历史任务或尚未到达的阶段可返回空值。后端耗时包含调度与结果同步，原生网格划分耗时见 Batch 运行回执。

在 `running` 状态下，`ansa_task_query` 可返回 `data.progress`。其中 `entered_at_ms` 是执行器进入最近一次观测阶段时的 Unix 毫秒时间戳，`stage` 取值如下。

| 阶段 | 含义 |
| --- | --- |
| `execute` | 主线程已领取任务，进入处理器 |
| `backup` | 备份及相关校验 |
| `cad_open` | CAD 替换导入调用 `base.Open` |
| `batch_run` | 执行 `batchmesh.RunSession` |
| `volume_mesh`、`volume_map` | 体网格生成 `VolumesMeshV`、六面体映射 `VolumesMap` |
| `readback` | 回读操作结果，仍可能失败 |
| `verify_model` | 处理器返回，执行器核对结果和模型 |

阶段只保留在内存中。短阶段可能漏采，原生调用阻塞期间可能无法刷新，重启后需重新观测。阶段不代表完成比例、剩余时间或成功凭据。没有阶段时按原任务状态处理，结果未知时沿用原编号核查，禁止换键重放。

`ansa_task_cancel(task_id=...)` 对未发送的 `queued` 任务立即取消；对已发送的 `queued/unknown` 任务写入 `cancel_pending`，等待执行器确认。`running` 任务明确拒绝取消。待取消不等于已取消。

## 历史与日志

`ansa_task_list(limit=30, state=None, before_sequence=None)` 直接读取当前运行目录的持久历史，不需要活动 ANSA 目标。

- `limit` 为严格整数 1–100；`state` 可选七种状态之一；`before_sequence` 为持久序号游标。
- `data.tasks` 返回 `task_id`、`operation_id`、`state`、`tool`、`dispatch`、`cancel_pending`、`target` 和 `model` 摘要，不返回请求参数、脚本或结果正文；共享后端在传输前提取摘要，避免多个大任务结果使历史列表超过通信帧限制。
- `has_more` 和 `next_before_sequence` 支持从新到旧的稳定续页；新任务不会挤入已开始的续页。游标只适用于同一运行目录。

`ansa_log_read(max_chars=65536)` 读取当前运行目录最新模型任务的持久结果/错误和最近最多 200 项任务元数据，不连接或执行 ANSA，不接受文件路径。`max_chars` 为 1–65536。回包用 `found/available` 区分无任务与无正文；最新任务没有结果时不退回旧结果。正文被截断时，内联 `result/error` 为 `null`，完整内容进入内容寻址的私有 JSON 附件，并返回 SHA-256。该工具不恢复未持久化的 stdout、外部控制台或安装日志。

## 本机记忆

`ansa_memory_read` 和 `ansa_memory_write` 在当前 `runtime_home` 的 SQLite 中读写明确指定的偏好和笔记，不连接 ANSA，不访问用户全局记忆。

- 读取：`key` 可选。按键返回 `found` 和 `record`；省略 key 时读取分页快照，`limit` 为 1–100。偏好使用 `after_key`，笔记使用 `before_note_sequence`。
- 偏好写入：`kind="preference"`、`key`、`value`、`expected_revision` 和可选 `note`。`expected_revision=0` 仅允许首次创建；更新须使用刚读取的 revision。
- 笔记写入：`kind="note"`、非空 `text` 和可选 `tag`；每次追加，返回持久 `sequence`。
- 记忆写入使用唯一 `operation_id`。相同请求和键返回原回执，换请求冲突；本地记忆写入不创建 ANSA `task_id`。

key 为 1–120 字符；文本和序列化 JSON 值最多 4000 字符；严格 JSON、有限数值和声明字段会被校验。错误码为 `MEMORY_CONFLICT`、`MEMORY_REJECTED` 或 `MEMORY_UNAVAILABLE`。

## 脚本预检与执行

`ansa_script_validate` 只解析 Python 并静态检查可见的 ANSA API 调用；它不执行脚本，也不保证参数、返回值和副作用适用。

`ansa_script_execute` 的参数为：

| 参数 | 契约 |
| --- | --- |
| `script` | 1–65536 字符的 UTF-8 文本；语法始终校验 |
| `validate` | 严格布尔值，默认 `true`；为 false 时仅跳过缺失 API 的前置拒绝 |
| `function_name` | 可选 Python 标识符，1–128 字符；不解析点分路径 |
| `allow_model_change` | 严格布尔值，默认 `false` |

脚本先执行顶层代码，再按名称查找并同步、零实参调用一次入口。脚本命名空间中的 `__name__` 为 `__ansa_mcp_task__`。有 `RESULT` 时优先使用；没有入口且没有 `RESULT` 为失败；入口返回 `None` 是合法的 JSON `null`。异步函数、生成器和返回值中的 awaitable/生成器会被拒绝。stdout/stderr 最多保留 65536 字符并标记 `stdout_truncated`。

脚本执行包按 UTF-8 JSON 字节数计，超过 128 KiB 时在所属私有会话完整存档，返回 `result_paged=true` 和 `result` 描述符。小结果的返回格式保持不变。调用方必须先检查该标志；不要把描述符当作原始 RESULT。通过 `ansa_mesh_evidence_page` 读取同一 report_id：`section="/result"` 对应原始 RESULT，`/result/rows` 等 JSON Pointer 可直接读取嵌套数组；`stdout`、`stdout_truncated`、`preflight` 位于同一存档的顶层。外层 stdout 为空不代表原脚本没有输出，原始标志和文本应从存档读取。

单个超大字符串按 16384 字符切片，页中 `paging_unit="string_chunks"`，`rows` 含 start/end/text，按返回顺序连接 text 恢复；offset/next_offset 以切片条数为单位。普通字段名最多 128 字符，JSON Pointer 最多 65536 字符；该上限计入任务参数与结果中两份路径及最坏 JSON 转义。单页仍保留 192 KiB 预算，存档保留 64 MiB 上限。较大的对象行须继续定位到嵌套字段。字符串是否分块按包含页列表封装的 JSON 字节预算判断，避免临界值存档后无法读取。

分页只读取已产生的观察结果，不会再次执行脚本；重复 operation_id 仍返回原任务及回执。证据带所属实例、会话、deck 和模型代次，不授予后续写权限，也不自动证明脚本执行之后的当前几何仍与历史结果相同。允许切换模型的脚本在存档前刷新模型身份，避免描述符绑定旧代次。此修复不改写历史超大 Journal 终态，也不会自动重放旧 unknown 任务。

入口不存在、参数不匹配或函数异常都可能发生在顶层副作用之后；错误文本包含“effects may exist”。默认不允许更换模型；失败或超时后查询原 `task_id/operation_id` 并独立回读。

## ANSA API 查询

`ansa_api_reference` 的 `action` 为 `lookup`、`search`、`modules` 或 `categories`，`limit` 为严格整数 1–20。

- `lookup` 和 `search` 的 `query` 必填；`lookup` 支持 `ansa.base.GetEntity` 形式，`search` 返回有界候选。
- `modules` 和 `categories` 要求空 `query`；可传精确 `module` 筛选。
- 支持的模块白名单为 `base`、`mesh`、`session`、`constants`、`connections`、`cad`、`morph`、`guitk`、`utils`、`batchmesh`、`kinetics`。
- 文档查询优先使用版本匹配的已安装官方帮助，缺失时回退运行时 docstring，并明确 `source_type`、`complete` 和截断字段。目录只统计公开顶层函数；分类是插件名称规则，不是官方分类或读写保证。

`validate` 和 API 目录都不执行发现的函数、不证明写入安全，也不替代目标/模型代次检查。
