"""Native ANSA control panel with callbacks kept at module scope."""

from __future__ import annotations

from typing import Any
import time
from html import escape
import unicodedata
from hashlib import sha256
from pathlib import Path
import struct
import tempfile


_WINDOW_TITLE = "ANSA MCP · 操作管理器"
_PANEL_KEY = "native_panel"
_REFRESH_MS = 500
_WINDOW_WIDTH = 880
_WINDOW_HEIGHT = 914

# Only the currently executing BCShow owns native widgets. A Ribbon script's
# exit destroys its windows, including BCOnExitHide windows; never reuse them.
GUI_HANDLES: dict[str, Any] = {_PANEL_KEY: None}


def _guitk():
    from ansa import guitk

    return guitk


def _require_window_lookup(guitk):
    missing = [name for name in ("BCGetTopLevelWidget", "BCGetTopWidget")
               if not callable(getattr(guitk, name, None))]
    if missing:
        raise RuntimeError("ANSA 原生面板缺少窗口查找能力：" + ", ".join(missing))


def _registered_window(context, guitk):
    """Use the registry only as a string existence check, never as a BCWindow handle."""
    _require_window_lookup(guitk)
    # A dock tab disappears from the top-level registry. Its top widget may
    # be the host, so retain the BCWindow owned by this active BCShow.
    if context["info"].get("docked") and context.get("alive"):
        return context["window"]
    proxy = guitk.BCGetTopLevelWidget(_WINDOW_TITLE)
    if proxy is None:
        return None
    anchor = context.get("anchor")
    if anchor is None:
        raise RuntimeError("ANSA 已登记原生面板，但缺少本模块的 根控件 句柄")
    window = guitk.BCGetTopWidget(anchor)
    if window is None:
        raise RuntimeError("无法从原生面板 根控件 获取有效的 BCWindow 句柄")
    context["window"] = window
    return window


def _info(context):
    return context["info"]


def _kernel_timer_id(bridge):
    return getattr(getattr(bridge, "timer", None), "_timer_id", None)


def _attach(bridge, context):
    context["bridge"] = bridge
    context["session_id"] = getattr(bridge.state, "session_id", None)
    context["info"].update(
        session_id=context["session_id"],
        timer_id=_kernel_timer_id(bridge),
        alive=True,
    )
    bridge._native_panel_context = context
    bridge._native_panel_enabled = True
    bridge.state.panel_info = context["info"]


def _detach(context):
    bridge = context.get("bridge")
    if bridge is not None and getattr(bridge, "_native_panel_context", None) is context:
        bridge._native_panel_context = None
    context["bridge"] = None


def _unbind_bridge(context, reason):
    """Detach this reusable window without leaving a stale bridge panel state."""
    bridge = context.get("bridge")
    if bridge is None:
        return
    state = bridge.state
    if hasattr(state, "panel_refresh"):
        state.panel_refresh = None
    current_info = getattr(state, "panel_info", None)
    if isinstance(current_info, dict):
        detached_info = dict(current_info)
        detached_info.update(alive=False, visible=False, close_reason=reason)
        state.panel_info = detached_info
    _detach(context)


def _forget_destroyed_context(context):
    """Drop handles after ANSA has removed the named window; never touch stale GUI objects."""
    context["visible"] = False
    context["alive"] = False
    context["timer_active"] = False
    context["close_requested"] = False
    context["info"].update(alive=False, visible=False, close_reason="destroyed")
    if context.get("show_returned"):
        _unbind_bridge(context, "destroyed")
        if GUI_HANDLES.get(_PANEL_KEY) is context:
            GUI_HANDLES[_PANEL_KEY] = None


def _stop_timer(context):
    if not context.get("timer_active"):
        return None
    try:
        _guitk().BCTimerStop(context["timer"])
        context["timer_active"] = False
        return None
    except Exception as exc:
        context["info"]["error"] = "面板刷新定时器停止失败：%s" % exc
        return exc


def _start_timer(context):
    if context.get("timer_active"):
        return
    timer_id = _guitk().BCTimerStart(context["timer"], _REFRESH_MS, False)
    context["timer_active"] = True
    context["refresh_timer_id"] = timer_id
    context["info"].update(timer_id=_kernel_timer_id(context["bridge"]), error=None)


def _cached_probe_is_current(state):
    if not state.connected.is_set() or not state.connected_backend_id:
        return False
    if getattr(state, "cached_probe_backend_id", None) != state.connected_backend_id:
        return False
    probe = getattr(state, "startup_probe", {})
    if not isinstance(probe, dict) or probe.get("backend_id") != state.connected_backend_id:
        return False
    started = probe.get("started_at")
    observed = getattr(state, "cached_probe_monotonic", None)
    return (isinstance(started, (int, float)) and isinstance(observed, (int, float))
            and observed >= started)


def _snapshot_from_cache(state):
    cached = getattr(state, "cached_probe", None)
    if isinstance(cached, dict):
        snapshot = dict(cached)
        snapshot["authorization"] = state.authorization
        cached_model = snapshot.get("model")
        if isinstance(cached_model, dict):
            model = dict(cached_model)
            model["write_enabled_confirmed"] = False
            model["detection"] = "缓存快照（实时写入状态由后端校验）"
            model["snapshot_cached"] = True
            observed_at = getattr(state, "cached_probe_at", None)
            if isinstance(observed_at, (int, float)):
                model["snapshot_age_seconds"] = max(0, int(time.time() - observed_at))
            if not _cached_probe_is_current(state):
                model["detection"] = "旧连接快照，等待重新读取"
        else:
            model = {
                "write_enabled": False,
                "write_enabled_confirmed": False,
                "detection": "等待自动读取模型状态",
            }
        snapshot["model"] = model
        return snapshot
    return {
        "model": {
            "write_enabled": False,
            "write_enabled_confirmed": False,
            "detection": "等待自动读取模型状态",
        },
        "authorization": state.authorization,
    }


def _refresh(context):
    bridge = context.get("bridge")
    if (not context.get("alive") or not context.get("visible")
            or bridge is None or context.get("close_requested")):
        return False
    state = bridge.state
    state.assert_main()
    snapshot = _snapshot_from_cache(state)
    from . import panel as core_panel

    guitk = _guitk()
    overview = dict(core_panel._overview_data(bridge, snapshot))
    from . import operation_list

    rows = overview.pop("rows", [])
    context["info"]["overview_data"] = overview
    operation_list.refresh(guitk, context, rows, overview.get("current_id"))
    labels = context["overview_widgets"]
    name = overview["model_name"]
    if len(name) > 32:
        name = name[:14] + "…" + name[-17:]
    guitk.BCLabelSetText(labels["model_name"], "<b>" + _label_text(name, 22) + "</b>")
    identity = f"{overview['solver_name']}  ·  {overview['target_label']}"
    if getattr(state, "pid", None):
        identity += f"  ·  PID {state.pid}"
    guitk.BCLabelSetText(labels["identity"], _label_text(identity))
    detail = context.get("detail")
    if detail and context.get("detail_status") is not state.backend_status:
        rendered = core_panel._render(bridge, context["widgets"], snapshot=snapshot)
        value = (rendered.get("commands", "") if detail == "commands" else
                 rendered.get("diagnostics", "") + "\n" + rendered.get("settings", ""))
        if context.get("detail_text") != value:
            guitk.BCTextEditSetText(context["widgets"]["detail"], value)
            context["detail_text"] = value
        context["detail_status"] = state.backend_status
    other = overview.get("other_target")
    guitk.BCSetVisible(context["other_target_frame"], isinstance(other, dict))
    if isinstance(other, dict):
        for key in ("model_name", "solver_name", "window_label"):
            guitk.BCLabelSetText(context["overview_widgets"]["other_" + key], _label_text(other.get(key, "未知")))
    _refresh_controls(context, guitk)
    _refresh_hex_review(context, guitk)
    backend = state.backend_status if isinstance(state.backend_status, dict) else {}
    bound = _owns_target(state)
    selection = context.get("selected") or {}
    action = selection.get("action")
    if action == "locate" and selection.get("scope_location"):
        action = "locate_scope"
    for key in ("query", "locate", "locate_scope"):
        visible = bound and not detail and not context.get("compact") and not context.get("picture_id") and action == key
        guitk.BCSetVisible(context["buttons"][key], bool(visible))
    guitk.BCSetVisible(context["buttons"]["connect"], not bound and state.connected.is_set())
    guitk.BCSetVisible(context["buttons"]["pause"], bound and not state.stopped.is_set())
    guitk.BCSetVisible(context["buttons"]["resume"], state.stopped.is_set())
    guitk.BCSetVisible(context["review_frame"], bound and bool(
        backend.get("hex_review") or backend.get("hex_review_stale")))
    deferred = bool(context.get("deferred") and context["deferred"] == context.get("hex_review_id"))
    waiting = bool(backend.get("hex_review"))
    guitk.BCSetVisible(context["hex_review_summary"], not deferred)
    guitk.BCSetVisible(context["buttons"]["hex_review"], waiting and not deferred)
    guitk.BCSetVisible(context["buttons"]["defer"], waiting and not deferred and not context.get("hex_review_pending"))
    guitk.BCSetVisible(context["buttons"]["revisit"], waiting and deferred)
    _refresh_picture(context, guitk, backend, bound and waiting and not deferred)
    context["paint_count"] += 1
    context["last_paint_tick"] = getattr(bridge.executor, "ticks", 0)
    context["info"].update(
        alive=True,
        visible=True,
        error=None,
        session_id=context["session_id"],
        timer_id=_kernel_timer_id(bridge),
        paint_count=context["paint_count"],
        last_paint_tick=context["last_paint_tick"],
    )
    return True


def _owns_target(state):
    status = state.backend_status if isinstance(state.backend_status, dict) else {}
    target = status.get("active_target")
    authorization = state.authorization
    return bool(
        state.connected.is_set() and isinstance(target, dict)
        and isinstance(authorization, dict) and authorization.get("active")
        and target.get("backend_id") == state.connected_backend_id == authorization.get("backend_id")
        and target.get("generation") == authorization.get("generation")
        and all(target.get(key) == value for key, value in state.identity().items())
    )


def _refresh_picture(context, gui, backend, available):
    review = backend.get("hex_review") or {}
    available = (available and isinstance(review, dict) and context.get("hex_review_id")
                 and review.get("review_image") and review.get("review_image_sha256")
                 and not context.get("hex_review_pending"))
    gui.BCSetVisible(context["buttons"]["picture"], bool(available))
    gui.BCSetVisible(context["buttons"]["original"], bool(available))
    if context.get("picture_id") and (
            not available or context["picture_id"] != context["hex_review_id"]):
        _hide_picture(context, gui)


def _hide_picture(context, gui):
    if context.pop("picture_id", None):
        gui.BCSetVisible(context["widgets"]["picture_area"], False)
        gui.BCLabelSetText(context["widgets"]["picture_label"], "")
        _release_picture(context)
        gui.BCSetVisible(context["pages"]["recent"], not context.get("compact") and not context.get("detail"))


def _release_picture(context):
    folder = context.pop("picture_folder", None)
    if folder:
        folder.cleanup()


def _on_original(_button, context):
    return _show_picture(context, True)


def _on_picture(_button, context):
    return _show_picture(context, False)


def _show_picture(context, original):
    bridge = _button_bridge(context)
    if not bridge or not _owns_target(bridge.state):
        return 0
    gui = _guitk()
    try:
        if context.get("picture_id"):
            _hide_picture(context, gui)
            if context.get("picture_original") == original:
                return 0
        review = bridge.state.backend_status.get("hex_review") or {}
        if (not review.get("review_id") or review["review_id"] != context.get("hex_review_id")
                or context.get("deferred") or context.get("hex_review_pending")):
            return 0
        path = Path(review["review_image"])
        if not path.is_absolute() or path.suffix.lower() != ".png" or not path.is_file():
            raise ValueError("需要本地 PNG 文件")
        limit = 32 * 1024 * 1024
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if (len(data) > limit or sha256(data).hexdigest() != review["review_image_sha256"]
                or not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or len(data) < 33):
            raise ValueError("评审图已改变或格式无效")
        width, height = struct.unpack_from(">II", data, 16)
        if not width or not height or max(width, height) > 16384 or width * height > 16000000:
            raise ValueError("评审图尺寸超出预览范围")
        widgets = context["widgets"]
        # Decode the exact bytes checked above, never reopen the mutable original.
        folder = context["picture_folder"] = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        copy = Path(folder.name) / "review.png"
        copy.write_bytes(data)
        if not gui.BCIconIsValid(str(copy)):
            raise ValueError("ANSA 无法读取评审图")
        display_width = width if original else min(width, 420)
        gui.BCLabelSetText(widgets["picture_label"],
                           f'<img src="{escape(copy.as_uri())}" width="{display_width}">')
        context["picture_original"] = original
        context["picture_id"] = review["review_id"]
        context["detail"] = None
        context["compact"] = False
        context["hex_review_feedback"] = None
        gui.BCSetVisible(widgets["detail"], False)
        gui.BCSetVisible(context["pages"]["recent"], False)
        gui.BCSetVisible(widgets["picture_area"], True)
        _refresh(context)
    except Exception as exc:
        _hide_picture(context, gui)
        _release_picture(context)
        context["hex_review_feedback"] = "无法预览，请核对方案图：" + str(exc)[:100]
        _refresh_after_hex_review_action(context)
    return 0


def _hex_review_record(state):
    status = state.backend_status if isinstance(state.backend_status, dict) else {}
    value = status.get("hex_review")
    if value is None or value == {}:
        return None, None
    if not isinstance(value, dict):
        return None, "后端推送的六面体方案信息格式无效。"
    review_id = value.get("review_id")
    phase = value.get("phase")
    summary = value.get("summary")
    plan_revision = value.get("plan_revision")
    approval_available = value.get("approval_available", True)
    revision_valid = type(plan_revision) is int or (phase == "finish" and plan_revision is None)
    if (not isinstance(review_id, str) or not review_id.strip()
            or not isinstance(phase, str) or not isinstance(summary, str)
            or not revision_valid or type(approval_available) is not bool):
        return None, "后端推送的六面体方案信息不完整，无法确认。"
    if phase == "restore":
        checkpoint_path = value.get("checkpoint_path")
        checkpoint_sha256 = value.get("checkpoint_sha256")
        backup_path = value.get("backup_path")
        if (not isinstance(checkpoint_path, str) or not checkpoint_path
                or not isinstance(backup_path, str) or not backup_path
                or not isinstance(checkpoint_sha256, str) or len(checkpoint_sha256) != 64
                or any(char not in "0123456789abcdef" for char in checkpoint_sha256)):
            return None, "检查点恢复信息不完整，无法确认。"
    return {
        "review_id": review_id,
        "phase": phase,
        "summary": summary,
        "plan_revision": plan_revision,
        "approval_available": approval_available,
        "state": value.get("state"),
    }, None


def _set_widget_enabled(guitk, widget, enabled):
    setter = getattr(guitk, "BCSetEnabled", None)
    if widget is not None and callable(setter):
        setter(widget, bool(enabled))


def _refresh_after_hex_review_action(context):
    try:
        _refresh(context)
    except Exception as exc:
        from .panel import _redact
        bridge = context.get("bridge")
        error = "六面体方案确认状态刷新失败：" + _redact(
            exc, getattr(bridge, "token", None)
        )
        context["info"]["error"] = error
        try:
            if context.get("hex_review_status") is not None:
                _guitk().BCLabelSetText(context["hex_review_status"], _label_text(error))
        except Exception:
            pass


def _refresh_hex_review(context, guitk):
    state = context["bridge"].state
    status = state.backend_status if isinstance(state.backend_status, dict) else {}
    review, malformed = _hex_review_record(state)
    review_id = review["review_id"] if review is not None else None
    if review_id != context.get("hex_review_id"):
        context["deferred"] = None
        context["hex_review_id"] = review_id
        context["hex_review_pending"] = None
        context["hex_review_feedback"] = None
        context["hex_review_error_before"] = None

    connected = state.connected.is_set()
    bound = _owns_target(state)
    if not connected:
        status_text = "MCP 后端未连接，无法确认六面体操作。"
        summary_text = "连接后端后，此处会显示当前绑定的方案摘要。"
        enabled = False
    elif not bound:
        status_text = "当前窗口不是 AI 当前绑定的 ANSA 目标，无法确认六面体操作。"
        summary_text = "请先点击“连接此窗口”，将 AI 当前目标绑定到此窗口。"
        enabled = False
    elif malformed is not None:
        status_text = malformed
        summary_text = "未显示不可确认的方案内容。"
        enabled = False
    elif review is None and status.get("hex_review_stale"):
        reason = "窗口绑定已变化" if status["hex_review_stale"] == "TARGET_CHANGED" else "模型代次已变化"
        status_text = reason + "，原六面体方案已失效。"
        summary_text = "请让 AI 核对当前窗口和模型后重新提交方案。"
        enabled = False
    elif review is None:
        status_text = "当前没有待确认的六面体方案。"
        summary_text = "后端推送待确认方案后，此处会显示摘要。"
        enabled = False
    else:
        pending = context.get("hex_review_pending") == review_id
        current_error = status.get("error")
        if (pending and current_error
                and current_error != context.get("hex_review_error_before")):
            from .panel import _redact
            bridge = context.get("bridge")
            context["hex_review_pending"] = None
            context["hex_review_feedback"] = "后端未接受六面体操作确认：" + _redact(
                current_error, getattr(bridge, "token", None)
            )
            pending = False
        phase = review["phase"]
        status_text = "待确认 · " + {"switch": "切换模型", "restore": "恢复检查点", "partition": "几何分块",
                                       "mesh": "划分网格", "finish": "结束流程"}.get(phase, phase or "未标注")
        if review["plan_revision"] is not None:
            status_text += "  |  方案修订：r{0}".format(review["plan_revision"])
        summary_text = "方案摘要：" + (review["summary"] or "（空）")
        approval_available = review["approval_available"]
        if not approval_available:
            status_text = ("已确认 · 检查点恢复仅执行一次" if phase == "restore"
                           else "方案已确认，等待受控执行")
        enabled = not pending and approval_available
        if pending:
            status_text += "  |  已提交，等待后端处理"

    feedback = context.get("hex_review_feedback")
    if feedback and bound:
        status_text = feedback + "  " + status_text
    guitk.BCLabelSetText(context["hex_review_status"], _label_text(status_text))
    guitk.BCLabelSetText(context["hex_review_summary"], _label_text(summary_text))
    _set_widget_enabled(guitk, context["buttons"].get("hex_review"), enabled)


def _model_phase(state):
    if not state.connected.is_set():
        return "offline", "等待后端"
    cached = getattr(state, "cached_probe", None)
    if (isinstance(cached, dict) and isinstance(cached.get("model"), dict)
            and _cached_probe_is_current(state)):
        return "ready", "已识别"
    probe = getattr(state, "startup_probe", {})
    if not isinstance(probe, dict) or probe.get("backend_id") != state.connected_backend_id:
        return "pending", "正在读取"
    if probe.get("state") == "failed":
        return "failed", "读取失败"
    started = probe.get("started_at")
    if (probe.get("state") == "retrying"
            or isinstance(started, (int, float)) and time.monotonic() - started >= 5):
        return "waiting", "等待响应"
    return "pending", "正在读取"


def _refresh_controls(context, guitk):
    state = context["bridge"].state
    status = state.backend_status if isinstance(state.backend_status, dict) else {}
    connected = state.connected.is_set()
    connection_error = context.get("connection_error")
    if connected and connection_error:
        probe = getattr(state, "startup_probe", {})
        probe = probe if isinstance(probe, dict) else {}
        if (connection_error["backend_id"] != state.connected_backend_id
                or connection_error["started_at"] != probe.get("started_at")):
            if context.get("action") == connection_error["text"]:
                context["action"] = None
            if context["info"].get("error") == connection_error["text"]:
                context["info"]["error"] = None
            context["connection_error"] = None
    pending = context.get("bind_pending")
    if pending:
        if not state.connected.is_set() or state.connected_backend_id != pending["backend_id"]:
            context["action"] = "连接结果未确认：后端已断开；重新连接后请检查当前目标。"
            probe = getattr(state, "startup_probe", {})
            probe = probe if isinstance(probe, dict) else {}
            context["connection_error"] = {
                "backend_id": state.connected_backend_id,
                "started_at": probe.get("started_at"), "text": context["action"],
            }
            context["bind_pending"] = None
        elif _owns_target(state):
            context["action"] = "连接成功：AI 当前目标已绑定到此 ANSA。"
            context["bind_pending"] = None
        elif status is not pending["prior_status"] and status.get("error"):
            from .panel import _redact
            context["action"] = "连接失败：" + _redact(status["error"], getattr(context["bridge"], "token", None))
            context["bind_pending"] = None
        elif time.monotonic() - pending["started"] >= 10:
            context["action"] = "连接结果尚未确认：请打开“诊断”核对当前目标；请求不会自动重试。"
            context["bind_pending"] = None
    own_target = _owns_target(state)
    phase, model_status = _model_phase(state)
    connection = "已连接到此窗口" if own_target else "等待连接此窗口" if connected else "等待后端"
    if state.stopped.is_set():
        admission = "已暂停"
    elif not connected:
        admission = "等待连接"
    elif phase != "ready":
        admission = "等待模型"
    else:
        admission = "可受理" if own_target else "待绑定"
    text = "连接：{0}  |  模型：{1}  |  任务：{2}".format(connection, model_status, admission)
    if not connected:
        default_action = "请在 AI 客户端启用 ANSA MCP Plugin，等待自动识别。"
    elif phase == "ready":
        overview = context["info"].get("overview_data", {})
        default_action = overview.get("next_step") or (
            "此窗口为当前目标，可在 AI 客户端发送任务。" if own_target
            else "模型已识别，请点击“连接此窗口”。")
    elif phase == "failed":
        default_action = "模型状态读取失败，请打开“诊断”查看原因，再点击“连接此窗口”。"
    elif phase == "waiting":
        default_action = "正在等待 ANSA 响应；如有对话框，请先处理，或等待当前操作完成。"
    else:
        default_action = "正在自动读取模型状态，无需先让 AI 调用查询工具。"
    action = context.get("action") or default_action
    if action == "连接成功：AI 当前目标已绑定到此 ANSA。":
        context["action"] = None
    context["info"].update(control_status=text, last_action=action)
    overview = context["info"].get("overview_data", {})
    task = overview.get("task_label", admission)
    feedback = status.get("panel_feedback")
    selection = context.get("selected") or {}
    if feedback and feedback[0] == selection.get("id") and selection.get("action"):
        action = feedback[1]
    if own_target and phase == "ready" and task == "等待任务" and action == default_action:
        action = ""
    if context.get("action") and context["action"].startswith(("已恢复任务", "已暂停任务")):
        context["action"] = None
    if own_target and task == "等待任务" and status.get("hex_review"):
        task = "等待确认"
    activity = overview.get("activity", "")
    if task == "等待任务" and own_target:
        task = "可接收"
    caption = task + ("　/　" + activity if activity else "")
    if overview.get("attention"):
        caption = "\u26a0 " + caption
    guitk.BCLabelSetText(context["control_status"], _label_text(caption, 48))
    guitk.BCSetVisible(context["action_status"], bool(action))
    if action:
        guitk.BCLabelSetText(context["action_status"], _label_text(action))


def _button_bridge(context):
    if not isinstance(context, dict) or not context.get("alive") or not context.get("visible") or context.get("close_requested"):
        return None
    return context.get("bridge")


def _button_error(context, message, exc):
    from .panel import _redact
    bridge = context.get("bridge")
    error = message + _redact(exc, getattr(bridge, "token", None))
    context["action"] = error
    context["info"]["error"] = error
    if bridge is not None:
        bridge.state.last_error = error
        if isinstance(exc, ConnectionError):
            probe = getattr(bridge.state, "startup_probe", {})
            probe = probe if isinstance(probe, dict) else {}
            context["connection_error"] = {
                "backend_id": bridge.state.connected_backend_id,
                "started_at": probe.get("started_at"), "text": error,
            }
    # 直接保留反馈，后续状态刷新不会抹去按钮错误。
    if context.get("action_status") is not None:
        _guitk().BCSetVisible(context["action_status"], True)
        _guitk().BCLabelSetText(context["action_status"], _label_text(error))


def _hide_context(context, reason):
    # Stop first while the native window callback still owns valid GUI handles.
    error = _stop_timer(context)
    context["alive"] = False
    context["visible"] = False
    context["info"].update(alive=False, visible=False, close_reason=reason)
    if error is not None:
        context["info"]["error"] = "面板刷新定时器停止失败：%s" % error
    # Keep the owner until BCShow returns, including ordinary X/Reject paths.
    # A shutdown arriving during callback unwind must still wait for it.


def _on_place_changed(window, position, context):
    if context.get("alive"):
        context["info"]["docked"] = position == _guitk().constants.BCInDock
    return 0


def _initial_dock(context):
    """ANSA requires a zero-delay callback immediately before BCShow."""
    if context.get("alive") and not context.get("close_requested"):
        try:
            gui = _guitk()
            if not getattr(context["bridge"], "_panel_placement_initialized", False):
                gui.BCWindowSetInitTabbedPosition(
                    context["window"], "Database", gui.constants.BCRightSide)
                context["bridge"]._panel_placement_initialized = True
            _is_docked(context, gui)
        except Exception as exc:
            context["info"]["dock_error"] = str(exc)
    return 0


def _is_docked(context, gui):
    check = getattr(gui, "BCWindowIsDocked", None)
    try:
        docked = bool(check(context["window"])) if callable(check) else False
    except Exception as exc:
        context["info"]["dock_error"] = str(exc)
        docked = None
    context["info"]["docked"] = docked
    return docked


def _on_timer(timer, context):
    """Window-owned BCTimer callback; data is the stable context, never a closure."""
    try:
        if not isinstance(context, dict) or not context.get("alive"):
            return 0
        if not context.get("visible"):
            return 0
        guitk = _guitk()
        window = _registered_window(context, guitk)
        if window is None:
            _forget_destroyed_context(context)
            return 0
        if context.get("close_requested"):
            _stop_timer(context)
            guitk.BCWindowReject(window)
            if context.get("visible"):
                _hide_context(context, "bridge_close")
            return 0
        _is_docked(context, guitk)
        _refresh(context)
    except Exception as exc:
        if isinstance(context, dict):
            context["info"]["error"] = "面板刷新失败：%s" % exc
        print("[ANSA MCP Plugin] native panel timer failed: %s" % exc)
    return 0


def _on_window_close(window, context):
    try:
        _hide_context(context, "x")
    except Exception as exc:
        context["info"]["error"] = "关闭面板失败：%s" % exc
        print("[ANSA MCP Plugin] native panel close failed: %s" % exc)
    return 0


def _on_window_accept(window, context):
    try:
        _hide_context(context, "accept")
    except Exception as exc:
        context["info"]["error"] = "关闭面板失败：%s" % exc
        print("[ANSA MCP Plugin] native panel accept failed: %s" % exc)
    return 1


def _on_window_reject(window, context):
    try:
        reason = "bridge_close" if context.get("close_requested") else "reject"
        _hide_context(context, reason)
    except Exception as exc:
        context["info"]["error"] = "关闭面板失败：%s" % exc
        print("[ANSA MCP Plugin] native panel reject failed: %s" % exc)
    return 1


def _on_bind(button, context):
    try:
        bridge = _button_bridge(context)
        if bridge is not None:
            if context.get("bind_pending"):
                return 0
            bridge.transport.request_bind()
            context["bind_pending"] = {
                "started": time.monotonic(),
                "backend_id": bridge.state.connected_backend_id,
                "prior_status": bridge.state.backend_status,
            }
            context["action"] = "连接请求已发送，正在等待后端确认…"
            _refresh(context)
    except Exception as exc:
        _button_error(context, "连接未完成：", exc)
    return 0


def _on_stop(button, context):
    try:
        bridge = _button_bridge(context)
        if bridge is not None:
            bridge.state.stopped.set()
            context["action"] = "已暂停任务接收和队列执行；正在执行的任务不会被强制中断。"
            _refresh(context)
    except Exception as exc:
        _button_error(context, "暂停任务失败：", exc)
    return 0


def _on_start(button, context):
    try:
        bridge = _button_bridge(context)
        if bridge is not None:
            bridge.state.stopped.clear()
            context["action"] = "已恢复任务接收和队列执行。"
            if not bridge.state.connected.is_set():
                context["action"] += "MCP 后端仍未连接。"
            _refresh(context)
    except Exception as exc:
        _button_error(context, "恢复任务失败：", exc)
    return 0


def _on_defer(_button, context):
    if _button_bridge(context):
        context["deferred"] = None if context.get("deferred") else context.get("hex_review_id")
        _refresh_after_hex_review_action(context)
    return 0


def _on_hex_review_approve(button, context):
    try:
        bridge = _button_bridge(context)
        if bridge is None:
            return 0
        state = bridge.state
        if not _owns_target(state):
            context["hex_review_feedback"] = "当前窗口不是 AI 当前绑定目标，确认未发送。"
            _refresh_after_hex_review_action(context)
            return 0
        review, malformed = _hex_review_record(state)
        if malformed is not None:
            context["hex_review_feedback"] = malformed + " 确认未发送。"
            _refresh_after_hex_review_action(context)
            return 0
        if review is None:
            context["hex_review_feedback"] = "当前没有待确认的六面体方案，确认未发送。"
            _refresh_after_hex_review_action(context)
            return 0
        if not review["approval_available"]:
            context["hex_review_feedback"] = "该方案已确认，不能重复确认。"
            _refresh_after_hex_review_action(context)
            return 0
        review_id = review["review_id"]
        if review_id == context.get("deferred"):
            return 0
        if review_id != context.get("hex_review_id"):
            context["hex_review_feedback"] = "六面体方案已更新，请查看最新摘要后再确认。"
            _refresh_after_hex_review_action(context)
            return 0
        if context.get("hex_review_pending") == review_id:
            return 0
        try:
            bridge.transport.request_hex_review_approval(review_id)
        except Exception as exc:
            from .panel import _redact
            context["hex_review_feedback"] = (
                "六面体操作确认未发送：" + _redact(exc, getattr(bridge, "token", None))
            )
            _refresh_after_hex_review_action(context)
            return 0
        context["hex_review_pending"] = review_id
        context["hex_review_error_before"] = (
            state.backend_status.get("error")
            if isinstance(state.backend_status, dict) else None
        )
        context["hex_review_feedback"] = "六面体操作确认已发送，等待后端处理。"
        _refresh_after_hex_review_action(context)
    except Exception as exc:
        from .panel import _redact
        bridge = context.get("bridge")
        context["hex_review_feedback"] = (
            "六面体操作确认流程失败：" + _redact(exc, getattr(bridge, "token", None))
        )
        _refresh_after_hex_review_action(context)
    return 0


def _label_text(value, columns=42):
    """在原生标签内安全显示并换行，避免长名称撑宽窗口。"""
    lines = []
    for line in str(value).replace("\r", "").split("\n"):
        start = width = 0
        for index, char in enumerate(line):
            units = 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1
            if width + units > columns:
                lines.append(line[start:index])
                start, width = index, 0
            width += units
        lines.append(line[start:])
    return "<span>" + "<br>".join(escape(line) for line in lines) + "</span>"


def _overview_grid(parent, rows, context, guitk, prefix=""):
    grid = guitk.BCGridLayoutCreate(parent)
    guitk.BCGridLayoutSetMargin(grid, 8)
    guitk.BCGridLayoutSetSpacing(grid, 12)
    guitk.BCGridLayoutSetColStretch(grid, 1, 1)
    for row, (key, title) in enumerate(rows):
        label = guitk.BCLabelCreate(grid, title)
        value = guitk.BCLabelCreate(grid, "正在读取…")
        guitk.BCGridLayoutAddWidget(grid, label, row, 0, guitk.constants.BCAlignLeft)
        guitk.BCGridLayoutAddWidget(grid, value, row, 1, guitk.constants.BCAlignLeft)
        context["overview_widgets"][prefix + key] = value


def _toggle_detail(context, key):
    if _button_bridge(context) is None:
        return 0
    try:
        guitk = _guitk()
        detail = None if context.get("detail") == key else key
        context["detail"] = detail
        context.pop("detail_status", None)
        guitk.BCSetVisible(context["widgets"]["detail"], bool(detail))
        guitk.BCSetVisible(context["pages"]["recent"], not detail and not context.get("compact"))
        _hide_picture(context, guitk)
        if _is_docked(context, guitk) is False:
            guitk.BCWindowSetSize(context["window"], _WINDOW_WIDTH,
                                  960 if detail else 250 if context.get("compact") else _WINDOW_HEIGHT)
        _refresh(context)
    except Exception as exc:
        _button_error(context, "展开详情失败：", exc)
    return 0


def _on_diagnostics(_button, context):
    return _toggle_detail(context, "diagnostics")


def _on_records(_button, context):
    return _toggle_detail(context, "commands")


def _on_compact(_button, context):
    context["compact"] = not context.get("compact")
    return _toggle_detail(context, None)


def _on_selection(view, context):
    if context.get("updating") or _button_bridge(context) is None:
        return 0
    try:
        gui = _guitk()
        item = gui.BCListViewGetSelectedItem(view)
        if item is not None:
            key = gui.BCListViewItemGetUserData(item)
            if key in context.get("visible_rows", {}) and key != context.get("highlight"):
                context["pinned"] = context["highlight"] = key
                _refresh(context)
    except Exception as exc:
        _button_error(context, "读取所选任务失败：", exc)
    return 0


def _on_filter(_box, index, context):
    if _button_bridge(context) is not None:
        context["filter_index"] = index
        _refresh(context)
    return 0


def _on_follow(_button, context):
    if _button_bridge(context) is not None:
        context["pinned"] = None
        _refresh(context)
    return 0


def _task_action(context, action):
    bridge = _button_bridge(context)
    if bridge is None or not _owns_target(bridge.state):
        return 0
    try:
        row = context.get("selected") or {}
        if (row.get("action") == action and not context.get("compact")
                and not context.get("detail") and not context.get("picture_id")):
            bridge.transport.request_panel_action(action, row["id"])
    except Exception as exc:
        _button_error(context, "请求失败：", exc)
    return 0


def _on_query(_button, context):
    return _task_action(context, "query")


def _on_locate(_button, context):
    return _task_action(context, "locate")


def _build_window(bridge, guitk):
    _require_window_lookup(guitk)
    if guitk.BCGetTopLevelWidget(_WINDOW_TITLE) is not None:
        raise RuntimeError("已存在同名 ANSA 原生窗口但缺少可复用上下文；拒绝重复创建")

    info = {
        "alive": True,
        "visible": False,
        "error": None,
        "close_reason": None,
        "session_id": getattr(bridge.state, "session_id", None),
        "timer_id": _kernel_timer_id(bridge),
        "paint_count": 0,
        "last_paint_tick": 0,
    }
    context = {
        "alive": True,
        "visible": False,
        "bridge": bridge,
        "session_id": info["session_id"],
        "close_requested": False,
        "show_returned": True,
        "timer_active": False,
        "refresh_timer_id": None,
        "paint_count": 0,
        "last_paint_tick": 0,
        "info": info,
        "widgets": {},
        "overview_widgets": {},
        "pages": {},
        "buttons": {},
        "window": None,
        "anchor": None,
        "timer": None,
        "action": None,
        "bind_pending": None,
        "hex_review_id": None,
        "hex_review_pending": None,
        "hex_review_feedback": None,
        "hex_review_error_before": None,
    }
    GUI_HANDLES[_PANEL_KEY] = context
    bridge._native_panel_context = context
    bridge.state.panel_info = info

    window = guitk.BCWindowCreate(_WINDOW_TITLE, guitk.constants.BCOnExitDestroy)
    context["window"] = window
    guitk.BCWindowSetModal(window, False)
    guitk.BCWindowShowTitleBarButtons(window, guitk.constants.BCMinimizeButton |
                                    guitk.constants.BCMaximizeButton | guitk.constants.BCCloseButton)
    guitk.BCWindowSetOnCloseFunction(window, _on_window_close, context)
    guitk.BCWindowSetAcceptFunction(window, _on_window_accept, context)
    guitk.BCWindowSetRejectFunction(window, _on_window_reject, context)

    anchor = guitk.BCFrameCreate(window)
    context["anchor"] = anchor
    root = guitk.BCBoxLayoutCreate(anchor, guitk.constants.BCVertical)
    guitk.BCBoxLayoutSetMargin(root, 6)
    guitk.BCBoxLayoutSetSpacing(root, 6)
    toolbar = guitk.BCBoxLayoutCreate(root, guitk.constants.BCHorizontal)
    for key, title, callback in (("connect", "连接此窗口", _on_bind), ("pause", "暂停接收", _on_stop),
                                 ("resume", "恢复接收", _on_start)):
        context["buttons"][key] = guitk.BCPushButtonCreate(toolbar, title, callback, context)
    from .operation_list import FILTERS
    combo = guitk.BCComboBoxCreate(toolbar, FILTERS)
    context["widgets"]["filter"] = combo
    guitk.BCComboBoxSetActivatedFunction(combo, _on_filter, context)
    guitk.BCSpacerCreate(toolbar)
    for key, title, callback in (("compact", "精简 / 展开", _on_compact),
                                 ("records", "记录", _on_records), ("diagnostics", "诊断", _on_diagnostics)):
        context["buttons"][key] = guitk.BCPushButtonCreate(toolbar, title, callback, context)
    header = guitk.BCBoxLayoutCreate(root, guitk.constants.BCHorizontal)
    labels = context["overview_widgets"]
    labels["model_name"] = guitk.BCLabelCreate(header, "正在识别模型…")
    guitk.BCSpacerCreate(header)
    labels["identity"] = guitk.BCLabelCreate(header, "")
    other = guitk.BCFrameCreate(root)
    context["other_target_frame"] = other
    _overview_grid(other, (("model_name", "目标模型"), ("solver_name", "求解器"),
                           ("window_label", "目标窗口")), context, guitk, "other_")
    guitk.BCSetVisible(other, False)
    context["control_status"] = guitk.BCLabelCreate(root, "正在读取…")
    context["action_status"] = guitk.BCLabelCreate(root, "")
    review_frame = guitk.BCFrameCreate(root)
    review_layout = guitk.BCBoxLayoutCreate(review_frame, guitk.constants.BCVertical)
    context["review_frame"] = review_frame
    guitk.BCLabelCreate(review_layout, "<b>六面体方案 · 仅确认当前阶段</b>")
    context["hex_review_status"] = guitk.BCLabelCreate(
        review_layout, "正在读取当前绑定和待确认方案…"
    )
    context["hex_review_summary"] = guitk.BCLabelCreate(review_layout, "")
    review_actions = guitk.BCBoxLayoutCreate(review_layout, guitk.constants.BCHorizontal)
    for key, title, handler in (("hex_review", "确认当前阶段", _on_hex_review_approve),
                                ("defer", "暂不确认", _on_defer), ("revisit", "查看待确认方案", _on_defer)):
        context["buttons"][key] = guitk.BCPushButtonCreate(review_actions, title, handler, context)

    picture_actions = guitk.BCBoxLayoutCreate(review_layout, guitk.constants.BCHorizontal)
    context["buttons"]["picture"] = guitk.BCPushButtonCreate(picture_actions, "评审图预览", _on_picture, context)
    context["buttons"]["original"] = guitk.BCPushButtonCreate(picture_actions, "原尺寸", _on_original, context)
    if all(callable(getattr(guitk, name, None)) for name in (
            "BCScrollAreaCreate", "BCScrollAreaSetWidget", "BCScrollAreaSetWidgetResizable", "BCIconIsValid")):
        area = guitk.BCScrollAreaCreate(root)
        frame = guitk.BCFrameCreate(area)
        layout = guitk.BCBoxLayoutCreate(frame, guitk.constants.BCVertical)
        label = guitk.BCLabelCreate(layout, "")
        guitk.BCSpacerCreate(layout)
        guitk.BCScrollAreaSetWidget(area, frame)
        guitk.BCScrollAreaSetWidgetResizable(area, True)
        context["widgets"].update(picture_area=area, picture_label=label)
        guitk.BCSetVisible(area, False)
    else:
        for key in ("picture", "original"):
            _set_widget_enabled(guitk, context["buttons"][key], False)
    splitter = guitk.BCSplitterCreate(root, guitk.constants.BCVertical)
    context["pages"]["recent"] = splitter
    widgets = context["widgets"]
    operations = guitk.BCListViewCreate(splitter, 4, ["操作", "范围", "状态", "耗时"], False)
    widgets["operations"] = operations
    guitk.BCListViewSetColumnResizeMode(operations, guitk.constants.BCAllColumns)
    guitk.BCListViewSetViewportText(operations, "暂无匹配的操作")
    guitk.BCListViewSetSelectionChangedFunction(operations, _on_selection, context)
    properties = guitk.BCListViewCreate(splitter, 2, ["操作属性　", "所选操作详情"], False)
    widgets["properties"] = properties
    guitk.BCListViewSetColumnWidthMode(properties, 0, guitk.constants.BCMaximumMode)
    guitk.BCListViewSetColumnResizeMode(properties, guitk.constants.BCLastColumn)
    guitk.BCListViewSetSelectionMode(properties, guitk.constants.BCNoSelection)
    detail = guitk.BCTextEditCreate(root, "")
    guitk.BCTextEditSetReadOnly(detail, True)
    guitk.BCTextEditSetWordWrap(detail, guitk.constants.BCWidgetWidth)
    guitk.BCTextEditSetWrapPolicy(detail, guitk.constants.BCWrapAtWordBoundaryOrAnywhere)
    context["widgets"]["detail"] = detail
    guitk.BCSetVisible(detail, False)
    footer = guitk.BCBoxLayoutCreate(root, guitk.constants.BCHorizontal)
    widgets["count"] = guitk.BCLabelCreate(footer, "")
    guitk.BCSpacerCreate(footer)
    for key, title, callback in (("follow", "跟随当前", _on_follow), ("query", "查询原任务", _on_query),
                                 ("locate", "仅显示失败单元", _on_locate),
                                 ("locate_scope", "仅显示原选区", _on_locate)):
        context["buttons"][key] = guitk.BCPushButtonCreate(footer, title, callback, context)
        guitk.BCSetVisible(context["buttons"][key], False)
    guitk.BCSetVisible(review_frame, False)
    for key in ("connect", "pause", "resume"):
        guitk.BCSetVisible(context["buttons"][key], False)
    if callable(getattr(guitk, "BCWindowSetInitSize", None)):
        guitk.BCWindowSetInitSize(window, _WINDOW_WIDTH, _WINDOW_HEIGHT)

    timer = guitk.BCTimerCreate(window)
    context["timer"] = timer
    guitk.BCTimerSetTimeoutFunction(timer, _on_timer, context)
    # ANSA can retain a queued callback beyond script completion. Mirror the
    # proven MCP panel's process anchor: keep callbacks, data and Python handle
    # wrappers alive, while BCOnExitDestroy releases native window resources.
    import ctypes
    retained = getattr(ctypes, "_ansa_mcp_plugin_native_panel_callbacks", None)
    if retained is None:
        retained = []
        ctypes._ansa_mcp_plugin_native_panel_callbacks = retained
    retained.append((context, window, anchor, timer, dict(context["widgets"]),
                     context["control_status"], context["action_status"],
                     _on_timer, _on_window_close, _on_window_accept,
                     _on_window_reject, _on_bind, _on_stop, _on_start,
                     dict(context["overview_widgets"]), dict(context["pages"]),
                     context["other_target_frame"], _on_diagnostics, dict(context["buttons"]),
                     context["hex_review_status"], context["hex_review_summary"],
                     _on_hex_review_approve, _on_compact, _on_records, _on_query, _on_locate, _on_defer,
                     _on_selection, _on_follow, _on_filter, _on_picture, _on_original))
    return context


def show_panel(bridge):
    """Display one script-owned window; rebuild native widgets after it closes."""
    bridge.state.assert_main()
    guitk = _guitk()
    _require_window_lookup(guitk)
    context = GUI_HANDLES.get(_PANEL_KEY)
    if context is not None:
        if context.get("close_requested") or not context.get("visible"):
            raise RuntimeError("原生面板正在关闭，确认关闭后才能重新打开")
        if context.get("bridge") is not bridge:
            raise RuntimeError("原生面板仍绑定到另一个桥接会话")
        # A second Ribbon click must not enter a nested BCShow on the same GUI.
        return context["window"]

    context = _build_window(bridge, guitk)
    window = context["window"]

    _attach(bridge, context)
    context["alive"] = True
    context["visible"] = True
    context["close_requested"] = False
    context["show_returned"] = False
    context["info"].update(alive=True, visible=True, error=None, close_reason=None)
    if context.get("timer") is None:
        raise RuntimeError("原生面板缺少窗口自身 BCTimer")
    if not context.get("timer_active"):
        _start_timer(context)

    try:
        # Let ANSA restore the user's placement on subsequent opens.
        if all(
            callable(getattr(guitk, name, None)) for name in
            ("BCTimerSingleShot", "BCWindowSetInitTabbedPosition", "BCWindowIsDocked",
             "BCWindowSetOnPlaceChangedFunction")
        ):
            try:
                guitk.BCWindowSetOnPlaceChangedFunction(window, _on_place_changed, context)
                guitk.BCTimerSingleShot(0, _initial_dock, context)
            except Exception as exc:
                context["info"]["dock_error"] = str(exc)
        guitk.BCShow(window)
    finally:
        # Even if ANSA closed a script window without a close callback, BCShow
        # has now returned. Only update Python state: all native widgets may
        # already have been destroyed by Open/New or script cleanup.
        context["show_returned"] = True
        _release_picture(context)
        context["alive"] = False
        context["visible"] = False
        context["timer_active"] = False
        context["info"].update(alive=False, visible=False,
                               close_reason=context["info"].get("close_reason") or "returned")
        _unbind_bridge(context, context["info"]["close_reason"])
        if GUI_HANDLES.get(_PANEL_KEY) is context:
            GUI_HANDLES[_PANEL_KEY] = None
        for key in ("window", "anchor", "timer", "control_status", "action_status"):
            context[key] = None
        context.pop("detail_status", None)
        context.pop("detail_text", None)
        context.pop("items", None)
        context.pop("visible_rows", None)
        context.pop("selected", None)
        context["widgets"] = {}
        context["overview_widgets"] = {}
        context["pages"] = {}
        context["buttons"] = {}
        context["other_target_frame"] = None
        context["hex_review_status"] = None
        context["hex_review_summary"] = None
    return None


def close_panel(bridge):
    """Request close from the panel timer; complete only after BCShow returned."""
    bridge.state.assert_main()
    context = getattr(bridge, "_native_panel_context", None)
    if not isinstance(context, dict) or context.get("bridge") is not bridge:
        return True

    if context.get("close_requested") and context.get("show_returned") and not context.get("visible"):
        context["info"].update(visible=False, close_reason="bridge_close")
        context["close_requested"] = False
        _unbind_bridge(context, "bridge_close")
        return True

    context["close_requested"] = True
    context["info"].update(alive=True, visible=bool(context.get("visible")),
                            close_reason="bridge_close_pending")
    if context.get("visible") and not context.get("timer_active"):
        _start_timer(context)
    return False
