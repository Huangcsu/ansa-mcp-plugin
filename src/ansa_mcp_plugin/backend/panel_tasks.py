"""Bounded summaries for native panels. Never send task payloads or result rows."""
from ansa_mcp_shared.operations import TASK_TOOLS, writes_model


def _mapping(value):
    return value if isinstance(value, dict) else {}


def locate_params(record):
    """Derive display requests only from verifiable original scopes."""
    task = record["task"]
    if task["tool"] == "mesh_scope_read" and record["state"] == "succeeded":
        result = _mapping(record.get("result"))
        params = task["params"]
        ids = params.get("entity_ids")
        digest = result.get("scope_sha256")
        if (result.get("read_only") is True and result.get("ok") is not False
                and params.get("entity_type") in ("FACE", "SHELL")
                and isinstance(ids, list) and 1 <= len(ids) <= 200
                and all(type(i) is int and i > 0 for i in ids) and len(set(ids)) == len(ids)
                and result.get("selection") == {**params, "entity_ids": sorted(ids)}
                and isinstance(digest, str) and len(digest) == 64):
            return {**params, "expected_scope_sha256": digest}
        return None
    if task["tool"] != "quality_report" or record["state"] != "succeeded":
        return None
    result = _mapping(record.get("result"))
    params = task["params"]
    ids = params.get("entity_ids")
    summary = _mapping(result.get("summary"))
    digest = result.get("scope_sha256")
    if (not isinstance(ids, list) or not 0 < len(ids) <= 2000 or params.get("paged")
            or result.get("ids_paged") or result.get("complete") is not True
            or result.get("usable_for_mutation") is False or result.get("entity_ids") != ids
            or summary.get("checked_count") != len(ids) or not summary.get("failed_count")
            or not isinstance(digest, str) or len(digest) != 64):
        return None
    return {**{k: params[k] for k in ("profile", "deck", "entity_ids")}, "expected_scope_sha256": digest}


def panel_task(record):
    task = record["task"]
    tool = task["tool"]
    params = _mapping(task.get("params"))
    result = _mapping(record.get("result"))
    timing = _mapping(record.get("timing"))
    epoch = task.get("model", {}).get("epoch")
    facts = []
    scope = {"model_summary": "全模型", "model_save": "全模型", "model_open": "全模型",
             "model_save_current": "全模型", "model_new": "全模型"}.get(tool, "")
    for key, unit in (("face_ids", "个面"), ("part_ids", "个部件"), ("volume_ids", "个体块"),
                      ("entity_ids", "个单元" if tool.startswith("quality_") else "个实体")):
        if isinstance(params.get(key), list):
            scope = f"{len(params[key])} {unit}"
            break
    warning = ""
    if tool in ("model_import", "model_export"):
        scope = {"visible": "可见", "all": "全模型", "replace": "替换模型", "merge": "合并"}.get(
            params.get("scope", params.get("mode")), "")
        facts.append(str(params.get("format", ""))[:16])
        if tool == "model_import" and result.get("ok") is True and result.get("geometry_verified"):
            after = _mapping(result.get("after"))
            if type(after.get("face_count")) is int:
                facts.append(f"{after['face_count']} 个面")
            if type(after.get("face_area_total")) in (int, float):
                facts.append(f"总面积 {after['face_area_total']:.3f}")
        if _mapping(result.get("backup")).get("saved") is True:
            facts.append("已保存备份")
    if tool in ("model_import", "model_open", "model_new"):
        next_epoch = _mapping(result.get("model_after")).get("epoch")
        if type(next_epoch) is int:
            epoch = next_epoch
    if tool == "model_summary" and type(result.get("entity_count")) is int:
        facts.append(f"实体总数 {result['entity_count']}")
    if tool.startswith("mesh_"):
        length = params.get("target_length", params.get("length"))
        if type(length) in (float, int):
            facts.append(f"目标尺寸 {length:g}")
        if params.get("element_type") in ("quad", "mixed", "tria"):
            facts.append(params["element_type"])
    if tool == "quality_report":
        summary = _mapping(result.get("summary"))
        if result.get("complete") is False or summary.get("unknown_count"):
            warning = "检查不完整"
        elif summary.get("failed_count"):
            warning = f"{summary['failed_count']} 未通过"
        for key, name in (("checked_count", "检查"), ("failed_count", "未通过"), ("unknown_count", "未知")):
            if type(summary.get(key)) is int:
                facts.append(f"{name} {summary[key]}")
        if result and result.get("complete") is not True:
            facts.append("检查不完整")
    if tool in ("mesh_scope_read", "panel_scope_locate"):
        scope = f"{params.get('entity_type')} × {len(params.get('entity_ids', []))}"
    if tool == "panel_scope_locate" and result.get("applied") is True:
        facts.append("已核对可见范围")
    if tool == "quality_locate" and result.get("display_changed") is True:
        facts.append(f"定位 {len(result.get('located_entity_ids', []))} 个单元")
    return {"task_id": record["task_id"], "operation_id": record["operation_id"], "tool": tool,
            "progress": record.get("progress"),
            "state": record["state"], "cancel_pending": record["cancel_pending"], "target": task["target"],
            "epoch": epoch, "elapsed_ms": timing.get("accept_to_complete_ms"), "scope": scope,
            "warning": warning,
            "accepted_ms": timing.get("accepted_at_ms"), "dispatched_ms": timing.get("dispatched_at_ms"),
            "facts": " · ".join(filter(None, facts)), "can_locate": locate_params(record) is not None,
            "access": "显示" if tool in ("quality_locate", "panel_scope_locate") else "未知" if tool not in TASK_TOOLS else "写入" if writes_model(tool) else "读取",
            "attention": result.get("ok") is False or (tool == "quality_report"
                          and _mapping(result.get("summary")).get("status") in ("failed", "incomplete")),
            "unverified": result.get("ok") is False}
