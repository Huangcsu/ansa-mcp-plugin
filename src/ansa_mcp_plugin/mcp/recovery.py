"""Describe one safe next step. Never issue a task or infer a successful rollback."""

import re

from ansa_mcp_shared.operations import READ_ONLY_TOOLS


def _step(action, message, tool=None, **arguments):
    step = {"action": action, "message": message, "replay_allowed": False}
    if tool:
        step["next_call"] = {"tool": tool, "arguments": arguments}
    return step


def guidance(reply, task_tool=None, reconciled=False):
    code = reply.error.code if reply.error else ""
    message = reply.error.message if reply.error else ""
    original = ({"task_id": reply.task_id} if reply.task_id else
                {"operation_id": reply.operation_id} if reply.operation_id else {})
    if original and (code == "TASK_UNKNOWN" or reply.status in ("queued", "running")):
        if code == "TASK_UNKNOWN":
            if reconciled:
                return _step("stop_and_verify", "原任务核对后仍未知。停止提交，检查执行记录、目标和模型实际变化。")
            return _step("reconcile_original", "按原编号核对一次。仍未知时停止提交，检查执行记录并独立回读模型。",
                         "ansa_task_query", **original, wait_ms=0)
        return _step("wait_original", "等待原任务，超时或请求取消均不代表执行已停止。",
                     "ansa_task_query", **original, wait_ms=3000)
    if code == "TASK_NOT_FOUND":
        return _step("verify_identifiers", "核对运行目录和原任务编号。双编号必须对应同一任务，未找到不能证明未执行。")
    if code == "QUERY_UNAVAILABLE" or code.startswith("BACKEND_"):
        return _step("check_connection", "核对后端与活动窗口，恢复连接后再核查原任务。", "ansa_connection_status")
    if code == "CANCEL_REJECTED" and original:
        return _step("reconcile_original", "取消未获确认，先核对原任务。", "ansa_task_query", **original, wait_ms=0)
    if code == "TASK_REJECTED" and message == "operation_id is already mapped to a different request":
        return _step("inspect_conflict", "此编号绑定了其他请求，先核对原操作及结果。", "ansa_task_query",
                     operation_id=reply.operation_id, wait_ms=0)
    if code == "TASK_FAILED" and task_tool not in READ_ONLY_TOOLS:
        return _step("verify_effects", "不能排除模型已变化。核对原执行记录、备份和目标，独立回读受影响范围后再决策。",
                     "ansa_connection_status")
    if code in ("TASK_FAILED", "TASK_EXPIRED", "TASK_REJECTED", "SNAPSHOT_REJECTED", "HEX_WORKFLOW_REJECTED"):
        if message in ("Model context is missing or stale", "Task model context is stale",
                       "Model replaced before dispatch", "Hex workflow model context is stale") and reply.target:
            return _step("refresh_model", "重新取得模型代次与 deck，重新定位实体并获取前置条件。",
                         "ansa_model_snapshot", expected_target=reply.target.model_dump())
        if message in ("Target context is missing or stale", "Task authorization is stale",
                       "Task session is stale", "No ANSA instance is bound by its panel",
                       "ANSA authorization differs from the active binding",
                       "Bound ANSA registration is unavailable", "Stale ANSA session",
                       "Stale backend authorization"):
            return _step("verify_target", "核对活动窗口，多个候选不明确时请用户选择，再读取快照。",
                         "ansa_connection_status")
    if code in ("TASK_CANCELLED", "TASK_EXPIRED"):
        return _step("review_terminal", "原任务已结束。核对派发和执行记录，重新确认操作需求及当前范围。")
    if code == "TASK_FAILED":
        if re.fullmatch(r".+ [0-9]+ does not exist in deck [0-9]+", message):
            return _step("resolve_entities", "停止沿用旧 ID。核对 deck，按名称或清单重新定位并核实实体归属。")
        if message.startswith("unsupported card field(s):"):
            return _step("check_arguments", "核对当前 deck 和实体类型支持的卡片字段，修正字段清单。")
        return _step("inspect_failure", "检查原错误和回读证据，核对模型、实体范围及工具前提。")
    if code == "TASK_REJECTED":
        return _step("check_preconditions", "核对原错误、参数、模型写入权限和任务前提，保留已有保护条件。")
    if code in {"QUERY_REJECTED", "MODEL_FEATURES_LIST_REJECTED", "MODEL_FEATURES_RECOGNIZE_REJECTED",
                "MESH_SURFACE_REJECTED", "MESH_SETTINGS_REJECTED", "HOLE_FILL_REJECTED",
                "FEATURE_TREATMENT_REJECTED", "BATCHMESH_RUN_REJECTED", "BATCHMESH_SHELL_REJECTED",
                "BATCHMESH_SESSION_REJECTED"} or message.startswith("reuse_operation_ids requires "):
        return _step("check_arguments", "对照当前工具 schema 和具体错误修正参数，核对必填字段和互斥选项。")
    if code == "SNAPSHOT_REJECTED":
        return _step("verify_target", "核对连接及当前目标后再获取快照。", "ansa_connection_status")
    return None
