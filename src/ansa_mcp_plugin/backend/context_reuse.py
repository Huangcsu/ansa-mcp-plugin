"""Compact historical read hints. Never feed cached evidence into write guards."""

SOURCES = {"entity_list", "entity_find", "model_summary", "mesh_scope_read"}


def _project(tool, result, deck):
    if tool == "model_summary":
        return {"summary": {k: result[k] for k in (
            "entity_count", "entity_counts", "counts_complete", "count_errors", "node_type"
        )}}
    if tool == "mesh_scope_read":
        # Only the requested roots, never expanded Macro/CONS neighbours.
        selection = result["selection"]
        if selection["deck"] != deck:
            raise ValueError("deck mismatch")
        groups = {selection["entity_type"]: selection["entity_ids"]}
        page = {}
    else:
        groups = {}
        for row in result["entities"]:
            entity = row["entity"] if tool == "entity_list" else row
            groups.setdefault(entity["type"], []).append(entity["id"])
        page = {k: result[k] for k in ("offset", "limit", "total")}
    scopes = []
    for kind, ids in groups.items():
        if (not isinstance(kind, str) or not kind or not isinstance(ids, list)
                or not 1 <= len(ids) <= 200 or any(type(i) is not int or i <= 0 for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("invalid entity references")
        scopes.append({"deck": deck, "entity_type": kind, "entity_ids": ids})
    return {**page, "scopes": scopes}


def recover(tasks, target, snapshot, operation_ids):
    if (not isinstance(operation_ids, list) or not 1 <= len(operation_ids) <= 8
            or any(not isinstance(i, str) or not 1 <= len(i) <= 128 for i in operation_ids)
            or len(set(operation_ids)) != len(operation_ids)):
        raise ValueError("reuse_operation_ids requires 1-8 distinct operation IDs")
    sources, last_write = tasks.context_sources(operation_ids, target, SOURCES)
    model, deck = snapshot["model"], snapshot["deck"]

    def resolve(operation_id):
        if operation_id not in sources:
            return {"reason": "source_unavailable"}
        seq, record = sources[operation_id]
        task, result = record["task"], record["result"]
        if task["target"] != target or task["model"] != {"epoch": model["epoch"]}:
            return {"reason": "context_changed"}
        if last_write is not None and last_write > seq:
            return {"reason": "write_since_read"}
        if model.get("detection") not in ("retained_model_lifetime", "retained_grid_lifetime"):
            return {"reason": "unverified_model"}
        try:
            # The ANSA proxy repr (identity_hint) is not a lifetime witness.
            if (any(result["model_after"][k] != model[k] for k in ("epoch", "database", "detection"))
                    or result.get("deck", task["params"].get("deck")) != deck):
                return {"reason": "context_changed"}
            return {"tool": task["tool"], "hint_only": True, **_project(task["tool"], result, deck)}
        except (KeyError, TypeError, ValueError, AttributeError):
            return {"reason": "incomplete_evidence"}

    return [{"operation_id": key, **resolve(key)} for key in operation_ids]
