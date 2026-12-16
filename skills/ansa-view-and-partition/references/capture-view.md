# 获取绑定窗口的 ANSA 视图

网格流程只从用户已绑定的 ANSA 窗口取得原生画布证据。Computer Use、桌面截图和 GUI 自动化不参与视角切换、原生弹窗确认或失败降级。需要剖面时，把经核验的同版 STEP 交给外部 CAD；已划 FE 的网格判断缺少窗口 `image/png` 时保留为 `incomplete`。

## 标准入口

`ansa_view_capture` 是各工具组共用的正式入口，接受：

- `operation_id`：本次视图任务的唯一键。
- `expected_target` 与 `expected_model`：最近从绑定目标取得的上下文。
- `view` 可选 `current`（当前，默认）、`front`（正视）、`left`（左视）、`top`（俯视）或 `isometric`（等轴测）。省略局部范围时，当前视角保留原取景，标准视角用 Zoom All。
- `focus` 在当前 schema 提供时可用。例如 `{"deck":1,"entity_type":"SHELL","entity_ids":[31,32]}`，实际值从本次回读取得。每次选择同一类型的 1–200 个已显示实体，支持 FACE、SHELL、SOLID。不要直接传质量报告编号、CONS、VOLUME 或原生类型别名。
- `ttl_seconds`：可选任务保留时限，默认 300 秒。

1. 核对当前绑定、模型代次、数据库和 deck。已有可靠上下文时直接使用。局部取景仅放大，不改变显隐。确需调整已授权的 FACE/SHELL 显示范围时，用 `ansa_model_inspect(action="visibility_snapshot")` 取得新鲜 `expected_visible`，再调用 `ansa_model_inspect(action="entity_visibility")` 并核对结果。不要将该显隐操作套用于 SOLID。
2. 为每个阶段和视角使用新的 `operation_id`，传入最新目标与模型上下文的完整对象以及所需 `view`。任务由所属 ANSA 主线程执行。回执仍为 `queued`、超时或结果未知时，只用原任务调用 `ansa_task_query`。
3. 从 MCP `content` 读取 `image/png`，核对目标、模型和视角。局部取景应返回 `data.result.scope="entity_focus"`，对照 `focus.entity_ids`、`native_type` 和 `bounds` 与预期范围。确认 `focus.visible_before_and_after` 及 `camera_restored`。显隐标志不能证明无遮挡。实际检查关键边界是否入画、FE 是否显示，必要时换方向或补全景。
4. 单张 PNG 上限为 384 KiB，最长边上限为 4096 像素。工具先取原生画布，超预算时按原比例缩小。缩小后仍超预算时，按失败回执处理。
5. 模型或目标不一致、回包没有 MCP `image/png` content、图像空白或被遮挡而无法判断、实例以 `-nogui` 启动、专用工具不可用或任务终态失败时，把依赖该视图的证据标为 `incomplete`，保留原生拓扑回读并说明缺口。Computer Use 和任意 GUI 自动化不能作为补取或恢复路径。
6. 把实际视图、显示范围、剖切位置（如有）、`operation_id` / `task_id`、图像元数据及配套原生回读记录到同一计划修订的 `acceptance.yaml`。

## 旧部署兼容路径

旧部署没有 `ansa_view_capture` 时，只有当前视角足以完成判断才使用 [capture_current_view.py](../scripts/capture_current_view.py)，通过 `ansa_script_execute` 在 ANSA 主线程取得当前画布。该兼容脚本返回 ANSA 机器上的 PNG 文件路径，不切换标准视图，也不操作原生弹窗。

1. 通过 `ansa_model_snapshot` 核对目标、模型代次、数据库绝对路径和 deck。只有已命名模型且路径能与当前快照核对时才使用脚本。需要的标准视图无法由原生脚本取得时，记录阻塞，不切换到 GUI 自动化。
2. 使用 ANSA 进程可写的项目产物目录。为每个视图选一个新的绝对 `.png` 路径，父目录须已存在。读取脚本全文，尾部追加一次调用并以字符串交给 `ansa_script_execute`。用 Python `repr` 或等效序列化构造实参，避免手工处理路径转义。

```python
RESULT = capture_current_view(
    "C:/work/part.ansa",
    1,
    "C:/work/evidence/part-before-cut.png",
)
```

3. 传最新 `expected_target`、`expected_model` 和单独的 `operation_id`。使用默认 `validate=true` 和 `allow_model_change=false`，省略 `function_name`。任务排队或超时后查询原任务。脚本核对数据库和 deck，仅发布一张新 PNG，保持当前视角、显示和模型内容。当前核对的原生接口为 ANSA 2026.1.0 的 `utils.SnapShot`；启动于 `-nogui` 的实例无法用此 API 获取画布。
4. 从回包取路径、SHA-256 和元数据，在宿主能够读取该文件时必须实际打开像素图再判断。远端宿主无法传递产物或无法查看像素时，将视图标为 `incomplete`。把实际视角、剖切位置、回包和配套拓扑记录到同一计划修订的 `acceptance.yaml`。
