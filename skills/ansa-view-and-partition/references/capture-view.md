# 获取当前 ANSA 视图

可从能访问目标 ANSA 窗口的宿主直接获取截图。需通过 ANSA 原生操作保存画布时，使用 [capture_current_view.py](../scripts/capture_current_view.py)。画面由当前 ANSA 图形窗口生成，视角、剖面和显示范围由执行前的窗口状态决定。

1. 通过 `ansa_model_snapshot` 核对目标、模型代次、数据库绝对路径和 deck。在同一窗口设置所需视角与局部显示。只有已命名模型且路径能与当前快照核对时才使用此脚本。其他情况可从宿主获取实际窗口截图并记录绑定。
2. 使用 ANSA 进程可写的项目产物目录。为每个视图选一个新的绝对 `.png` 路径，父目录须已存在。读取脚本全文，尾部追加一次调用并以字符串交给 `ansa_script_execute`。用 Python `repr` 或等效序列化构造实参，避免手工处理路径转义。下面只是尾部调用形状，实际值来自当前快照和产物目录。

```python
RESULT = capture_current_view(
    "C:/work/part.ansa",
    1,
    "C:/work/evidence/part-before-cut.png",
)
```

3. 传最新 `expected_target`、`expected_model` 和单独的 `operation_id`。使用默认 `validate=true` 和 `allow_model_change=false`，省略 `function_name`。MCP 把脚本作为执行任务派给 ANSA 主线程。脚本读取数据库、deck，并仅发布一张新 PNG，保持当前视角、显示和模型内容。当前核对的原生接口为 ANSA 2026.1.0 的 `utils.SnapShot`。启动于 `-nogui` 的实例无法用此 API 获取画布。
4. 从回包取路径和 SHA-256。在宿主支持时以图片打开或展示 PNG，并肉眼检查画面可读、有目标几何且视角正确。输出路径在 ANSA 所在机器上，远端宿主需要其正常的产物传递能力。无法取得像素时，将视图标记为待验收，保留原生拓扑回读。把实际视角、剖切位置、回包和配套拓扑记录到同一计划修订的 `acceptance.yaml`。
