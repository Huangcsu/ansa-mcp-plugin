"""Admission rules for a target explicitly enrolled in complex hex meshing."""

from hashlib import file_digest, sha256
import json
from zlib import crc32
from math import isfinite
from pathlib import Path
from uuid import uuid4

from ansa_mcp_shared.operations import writes_model
from ansa_mcp_shared.grid_merge import coincident_grid


_NON_MESH_WRITES = frozenset({
    "model_save", "model_save_current", "model_autosave", "model_export",
    "entity_visibility", "panel_scope_locate", "mesh_settings_update",
})
_FACE_WRITES = frozenset({
    "mesh_seed_apply", "mesh_seed_edit", "mesh_map_block_apply", "mesh_map_block_local_apply",
    "mesh_cad_map_apply", "mesh_annular_source_apply", "mesh_mapped_surface",
    "mesh_map_blocks_apply",
})
_VOLUME_WRITES = frozenset({
    "mesh_map_block_caps_apply", "mesh_map_block_fill_apply", "mesh_map_block_rework_apply",
})
_TOPOLOGY_PLANS = {
    "geometry_remove_double_plan": ("geometry_remove_double_apply", "重复面去重"),
    "mesh_circular_plan": ("mesh_circular_apply", "圆面 O-grid"),
    "mesh_regions_plan": ("mesh_regions_apply", "体域识别"),
}
_FACE_READS = frozenset({
    "geometry_sweep_candidates", "mesh_map_block_plan", "mesh_map_block_local_plan",
    "mesh_cad_map_plan", "mesh_annular_source_plan", "mesh_map_blocks_plan",
})
_VOLUME_READS = frozenset({"mesh_map_block_inspect"})


def _file(path, suffixes):
    path = Path(path)
    if not path.is_absolute() or path.suffix.casefold() not in suffixes:
        raise ValueError(f"Expected an absolute {' / '.join(sorted(suffixes))} path")
    return path.resolve()


def _digest(path, limit=512 * 1024 * 1024):
    if not path.is_file() or (limit is not None and path.stat().st_size > limit):
        raise ValueError(f"Missing or oversized evidence file: {path.name}")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _section(value, key):
    item = value.get(key)
    if not isinstance(item, dict):
        raise ValueError(f"CAD receipt requires the {key} object")
    return item


def _ids(params, category):
    if category == "volume_ids":
        return set(params.get("volume_ids") or (
            [params["volume_id"]] if params.get("volume_id") is not None else []))
    if "face_groups" in params:
        return {face for group in params["face_groups"] for face in group}
    return set(params.get("face_ids") or [face["id"] for face in params.get("faces", [])])


def _review_sweep(review, records):
    """Bind one prepared group to native primary Macro membership and its exact parameters."""
    shells = sorted(review["shell_ids"])
    faces = set(review["face_ids"])
    if not shells or review["volume_ids"] or len(set(shells)) != len(shells):
        raise ValueError("Sweep requires unique SHELL IDs without a VOLUME selection")
    reports = {}
    pages = {}
    scopes = []
    for record in records:
        task, result = record["task"], record["result"]
        kind, params = task["tool"], task["params"]
        if result.get("ok") is not True:
            raise ValueError("Sweep evidence must be successful")
        if kind == "mesh_evidence_page":
            section = result["section"].removeprefix("/")
            if section not in {"groups", "macros"}:
                raise ValueError("Expected sweep groups or scope macros page")
            key = (result["report_id"], result["sha256"], section)
            pages.setdefault(key, []).extend(result["rows"])
        elif kind == "mesh_sweep_prepare" and result.get("status") == "ready_for_existing_sweep":
            reports[(result["report_id"], result["sha256"], "groups")] = params["deck"]
        elif kind == "mesh_scope_read" and params["entity_type"] == "FACE":
            scopes.append((params, result))
        else:
            raise ValueError("Sweep requires ready preparation and FACE scope evidence")

    matches = [row for key, deck in reports.items() for row in pages.get(key, [])
               if row["sweep_params"]["shell_ids"] == shells and row["sweep_params"]["deck"] == deck]
    if len(matches) != 1:
        raise ValueError("Expected exactly one prepared sweep group matching the reviewed SHELL IDs")
    group = matches[0]
    params = group["sweep_params"]
    fe_only = params.get("require_fe_only") is True
    if fe_only:
        if faces or scopes or review.get("freeze_source"):
            raise ValueError("FE-only sweep requires explicit SHELLs without FACE scope or freezing")
    elif not faces:
        raise ValueError("CAD sweep requires explicit source FACE scope")
    pentas = group["estimated_solids"]["CPENTA"]
    if pentas and not review.get("allow_cpenta"):
        raise ValueError("This sweep requires explicit CPENTA approval")
    covered = set()
    for selection, result in scopes:
        if selection["deck"] != params["deck"] or not set(selection["entity_ids"]) <= faces:
            raise ValueError("Sweep FACE readback outside reviewed deck or scope")
        macros = result.get("macros")
        if macros is None:
            macros = pages.get((result["report_id"], result["sha256"], "macros"), [])
        for macro in macros:
            if macro["primary"] and macro["face_ids"] and set(macro["face_ids"]) <= faces:
                covered.update(macro["shell_ids"])
    if not fe_only and not set(shells) <= covered:
        raise ValueError("Source SHELLs must belong to reviewed FACE Macros")
    review["sweep_params"] = dict(params)
    return (f" · SHELL {shells} · deck {params['deck']} · PID {params['property_id']}"
            f" · 方向 {params['direction']} · 距离 {params['distance']} · {params['steps']} 层"
            f" · CPENTA {pentas} · 冻结源壳 {bool(review.get('freeze_source'))}")


def _merge_detail(request, evidence):
    if request.get("action") != "merge_nodes" or not request.get("pairs"):
        raise ValueError("Expected explicit GRID pairs")
    labels = []
    used = set()
    for pair in request["pairs"]:
        for side in ("source", "target"):
            node = pair[side]
            fields = node["expected_fields"]
            key = (request["deck"], node["id"])
            if (key in used or node["type"] != "GRID" or fields.get("CP") not in (None, "", 0, "0")
                    or evidence.get(key) != [fields[k] for k in ("X1", "X2", "X3")]):
                raise ValueError("GRID pairs require distinct IDs and matching native coordinate readbacks")
            used.add(key)
        source, target = pair["source"]["id"], pair["target"]["id"]
        if not coincident_grid(evidence[request["deck"], source], evidence[request["deck"], target]):
            raise ValueError(f"GRID {source} and {target} are not coincident")
        labels.append(f"{source}→{target}")
    backup = _file(request["backup_path"], {".ansa"})
    if backup.exists() or not backup.parent.is_dir():
        raise ValueError("GRID merge requires a new backup path")
    return f"仅合并一次 GRID，保留箭头右侧节点：{', '.join(labels)}\n备份 {backup}"


def _scope_from_receipts(tasks, operations, target, model, after_ms, phase, sweep_records=None, merge=False):
    scopes = {"face_ids": set(), "volume_ids": set()}
    for operation_id in operations:
        record = tasks.get(operation_id=operation_id)
        if not record or record["state"] != "succeeded" or not isinstance(record["result"], dict):
            raise ValueError(f"Readback task did not succeed: {operation_id}")
        task = record["task"]
        if (task["target"] != target or task["model"] != model
                or record["timing"]["accepted_at_ms"] < after_ms):
            raise ValueError(f"Readback target, model or evidence is stale: {operation_id}")
        kind, params = task["tool"], task["params"]
        if merge:
            result = record["result"]
            if kind != "node_coordinates" or result.get("missing") or result.get("deck") != params["deck"]:
                raise ValueError("Use complete GRID coordinate readbacks for merge")
            coords = scopes.setdefault("coordinates", {})
            for row in result["nodes"]:
                key = (params["deck"], row["entity"]["id"])
                if key in coords or row["entity"]["type"] != "GRID":
                    raise ValueError("Duplicate or invalid GRID evidence")
                coords[key] = row["coordinates"]
            continue
        if sweep_records is not None:
            sweep_records.append(record)
            if kind in {"mesh_evidence_page", "mesh_sweep_prepare"}:
                continue
        if phase == "partition":
            if kind != "geometry_partition_plan":
                raise ValueError("In-place partition review requires a native partition plan")
            scopes["face_ids"].update(_ids(params, "face_ids"))
        elif kind == "mesh_scope_read" and params["entity_type"] in {"FACE", "VOLUME"}:
            scopes[params["entity_type"].lower() + "_ids"].update(params["entity_ids"])
        elif kind in _TOPOLOGY_PLANS:
            if phase != "mesh" or len(operations) != 1 or sweep_records is not None:
                raise ValueError("Review a single native topology plan separately")
            result = record["result"]
            if (result.get("ok") is not True or result.get("apply_available") is not True
                    or not result.get("review_face_ids")):
                raise ValueError("A verified FACE scope is required")
            scopes["face_ids"].update(result["review_face_ids"])
            operation, label = _TOPOLOGY_PLANS[kind]
            scopes["topology_request"] = {
                "tool": operation, "label": label,
                "params": {**params, "expected_plan_sha256": result["plan_sha256"]},
            }
        elif kind == "mesh_solid_property_plan":
            if phase != "mesh" or len(operations) != 1 or sweep_records is not None:
                raise ValueError("Review PSOLID creation separately from meshing")
            scopes["face_ids"].update(params["face_ids"])
            scopes["property_request"] = {**params, "expected_plan_sha256": record["result"]["plan_sha256"]}
        elif kind in _FACE_READS:
            scopes["face_ids"].update(_ids(params, "face_ids"))
        elif kind in _VOLUME_READS:
            scopes["volume_ids"].update(_ids(params, "volume_ids"))
        else:
            raise ValueError(f"Task does not read explicit partition or mesh topology: {operation_id}")
    return scopes


def _check_switch_image(review):
    # The template writes these ASCII fields as PNG tEXt chunks. Never inflate image data.
    expected = {"revision": str(review["plan_revision"]), "review_plan_sha256": review["plan_sha256"],
                "partition_sha256": review["step_sha256"], "plan_sha256": review["cad_plan_sha256"]}
    if review.get("source_sha256"):
        expected["source_sha256"] = review["source_sha256"]
    with Path(review["review_image"]).open("rb") as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
    if sha256(data).hexdigest() != review["review_image_sha256"] or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected the unchanged review PNG")
    found = {}
    pos = 8
    while pos + 12 <= len(data):
        end = pos + 8 + int.from_bytes(data[pos:pos+4], "big")
        kind = data[pos+4:pos+8]
        if end + 4 > len(data) or crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], "big"):
            raise ValueError("Invalid review PNG chunk")
        if kind == b"tEXt":
            key, _, value = data[pos+8:end].partition(b"\0")
            name = key.decode("latin1")
            if name in expected:
                if name in found or value != expected[name].encode("ascii"):
                    raise ValueError(f"Review PNG metadata mismatch: {name}")
                found[name] = expected[name]
        pos = end + 4
        if kind == b"IEND":
            if pos == len(data) and found == expected:
                return
            break
    raise ValueError("Incomplete review PNG metadata; regenerate the template image")


def _check_export(request):
    path = _file(request["step_path"], {".step", ".stp"})
    receipt_path = _file(request["export_receipt"], {".json"})
    if receipt_path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("CAD export receipt exceeds 16 MiB")
    receipt_bytes = receipt_path.read_bytes()
    receipt = json.loads(receipt_bytes.decode("utf-8"))
    if not isinstance(receipt, dict):
        raise ValueError("CAD receipt must be a JSON object")
    data = _section(receipt, "data")
    if "receipt_contract" in receipt:
        readback = _external_readback(receipt, request)
    elif (receipt.get("ok") is True and receipt.get("status") == "exported"
          and data.get("plan_sha256") == request["cad_plan_sha256"]):
        readback = _section(data, "step_readback")
    else:
        raise ValueError("Expected a successful MCP or independent CAD export receipt")
    block_count, shared_count = readback.get("block_count", 0), readback.get("shared_face_count", 0)
    if (readback.get("shared_topology_verified") is not True
            or type(block_count) is not int or type(shared_count) is not int
            or block_count < 2 or shared_count < 1
            or block_count != len(data.get("blocks", [])) or shared_count != len(data.get("interfaces", []))):
        raise ValueError("The reviewed STEP requires a successful shared-topology export receipt")
    digest = _digest(path)
    if not any(isinstance(item, dict) and item.get("kind") == "partitioned_step" and item.get("sha256") == digest
               for item in receipt.get("artifacts") or []):
        raise ValueError("Reviewed STEP does not match its export artifact SHA-256")
    source_sha = (receipt["plan"] if "receipt_contract" in receipt else data).get("source_sha256")
    if request.get("source_step_path"):
        actual = _digest(_file(request["source_step_path"], {".step", ".stp"}))
        if source_sha and actual != source_sha:
            raise ValueError("Source STEP differs from export receipt")
        source_sha = actual
    return {"source_sha256": source_sha, "step_path": str(path), "step_sha256": digest, "export_receipt": str(receipt_path),
            "export_receipt_sha256": sha256(receipt_bytes).hexdigest()}


def _external_readback(receipt, request):
    plan = _section(receipt, "plan")
    producer = _section(receipt, "producer")
    evidence = _section(receipt, "independent_verification")
    ownership = _section(evidence, "ownership")
    readback = _section(evidence, "step_readback")
    source = _file(request.get("source_step_path") or "", {".step", ".stp"})
    shared = readback.get("shared_face_count", 0)
    outer = ownership.get("external_face_count", 0)
    if (receipt["receipt_contract"] != "ansa.partition_review.step_receipt.v1"
            or producer.get("kind") != "external_script"
            or plan.get("revision") != request["plan_revision"]
            or plan.get("plan_sha256") != request["cad_plan_sha256"]
            or plan.get("source_sha256") != _digest(source)
            or not all(evidence.get(key) for key in ("method", "verifier", "source_shape", "source_boundary"))
            or ownership.get("block_count") != readback.get("block_count")
            or ownership.get("shared_face_count") != shared or type(shared) is not int
            or type(outer) is not int or outer < 1
            or ownership.get("shared_face_uses") != 2 * shared
            or ownership.get("block_face_uses") != outer + 2 * shared
            or ownership.get("distinct_face_count") != outer + shared):
        raise ValueError("External STEP requires source hash, same-revision CAD plan and independent readback evidence")
    return readback


class HexWorkflow:
    def __init__(self, target, baseline_ms):
        self.target = target
        self.baseline_ms = baseline_ms
        self.pending = None
        self.approved = None
        self.new_task = None
        self.import_task = None
        self.restore_task = None
        self.first_mesh_task = None
        self.last_write = None

    @staticmethod
    def guards(tool):
        return writes_model(tool) and tool not in _NON_MESH_WRITES

    def _last_write_result(self, tasks):
        return tasks.get(task_id=self.last_write) if self.last_write else None

    def status(self, tasks=None, model=None, target=None):
        if tasks is not None and model is not None:
            self.reconcile_restore(tasks, model)
        candidate = self.pending or self.approved
        result = {"protected": True, "state": "pending" if self.pending else
                  "approved" if self.approved else "planning",
                  "approval_available": self.pending is not None}
        if candidate:
            # Return detached plain data suitable for both MCP and the native panel.
            result.update({key: candidate[key] for key in (
                "review_id", "phase", "summary", "plan_revision", "plan_sha256", "model",
                "face_ids", "volume_ids", "shell_ids", "freeze_source", "step_path", "step_sha256",
                "checkpoint_path", "checkpoint_sha256", "backup_path") if key in candidate})
            if candidate is self.approved and candidate["phase"] == "restore" and self.restore_task:
                result["state"] = "restore_consumed"
                result["restore_task_id"] = self.restore_task
            if model is not None:
                expected = candidate["model"]
                if candidate is self.approved and candidate["phase"] == "switch" and self.new_task:
                    last = tasks.get(task_id=self.import_task or self.new_task)
                    if last and last["state"] == "succeeded":
                        after = (last["result"] or {}).get("model_after") or {}
                        expected = {"epoch": after.get("epoch")}
                        result["state"] = "awaiting_mesh_review" if self.import_task else "awaiting_import"
                        result["model"] = expected
                if (candidate is self.approved and self.last_write
                        and (candidate.get("sweep_params") or candidate.get("topology_request")
                             or candidate.get("merge_request"))):
                    result.update(state="consumed", requires_new_review=True)
                if target != self.target or model != expected:
                    result.update(state="stale", requires_new_review=True, current_model=model,
                                  reason="TARGET_CHANGED" if target != self.target else "MODEL_EPOCH_CHANGED")
        if self.first_mesh_task:
            result["first_mesh_task_id"] = self.first_mesh_task
        return result

    def propose(self, tasks, target, model, review):
        # A client may propose the next stage without polling status after Open.
        self.reconcile_restore(tasks, model)
        if target != self.target:
            # Rebinding the same native model invalidates proofs but keeps protection.
            self.target = target
            self.pending = self.approved = self.new_task = self.import_task = self.restore_task = self.first_mesh_task = None
            self.last_write = None
        phase = review["phase"]
        review.pop("sweep_params", None)
        review.pop("property_request", None)
        review.pop("topology_request", None)
        if phase == "finish":
            detail = "解除本窗口六面体任务的写入检查"
        else:
            plan = _file(review["plan_path"], {".yaml", ".yml"})
            if _digest(plan, 1024 * 1024) != review["plan_sha256"]:
                raise ValueError("Plan file SHA-256 differs from the proposed revision")
            review["plan_path"] = str(plan)
            image = review.get("review_image")
            if image:
                image = _file(image, {".png"})
                if _digest(image, 32 * 1024 * 1024) != review["review_image_sha256"]:
                    raise ValueError("Review image SHA-256 differs from the proposed revision")
                review["review_image"] = str(image)
            if phase == "switch":
                review.update(_check_export(review))
                if image:
                    _check_switch_image(review)
                backup = _file(review["backup_path"], {".ansa"})
                if backup.exists() or not backup.parent.is_dir():
                    raise ValueError("The approved switch requires a new backup path")
                review["backup_path"] = str(backup)
                detail = (f"备份 {backup.name} → 新建空数据库 → 导入 {Path(review['step_path']).name}"
                          f" · STEP {review['step_sha256'][:12]}")
            elif phase == "restore":
                checkpoint = _file(review["checkpoint_path"], {".ansa"})
                if _digest(checkpoint, None) != review["checkpoint_sha256"]:
                    raise ValueError("Checkpoint file SHA-256 differs from the proposed review")
                backup = _file(review["backup_path"], {".ansa"})
                if backup.exists() or not backup.parent.is_dir():
                    raise ValueError("The approved restore requires a new backup path")
                review.update(checkpoint_path=str(checkpoint), backup_path=str(backup))
                detail = (f"目标窗口 {target['instance_id']} · 当前模型 epoch {model['epoch']}\n"
                          f"先备份当前模型到 {backup}，再恢复 {checkpoint}\n"
                          f"检查点 SHA-256 {review['checkpoint_sha256']}")
            else:
                last = self._last_write_result(tasks)
                after_ms = self.baseline_ms
                if last:
                    completed = last["timing"]["completed_at_ms"]
                    if completed is None:
                        raise ValueError("Reconcile the previous guarded write first")
                    after_ms = max(after_ms, completed)
                    self.baseline_ms = after_ms
                sweep_records = [] if phase == "mesh" and review.get("shell_ids") else None
                merge = review.get("merge_request")
                if merge and (phase != "mesh" or sweep_records is not None or review["face_ids"] or review["volume_ids"]):
                    raise ValueError("Review a GRID merge separately")
                scopes = _scope_from_receipts(
                    tasks, review["readback_operations"], target, model, after_ms, phase, sweep_records, bool(merge))
                face_ids, volume_ids = set(review["face_ids"]), set(review["volume_ids"])
                if not (face_ids or volume_ids or merge) and sweep_records is None:
                    raise ValueError("Explicit FACE or VOLUME scope is required")
                if not face_ids <= scopes["face_ids"] or not volume_ids <= scopes["volume_ids"]:
                    raise ValueError("Native readbacks do not cover the proposed FACE/VOLUME scope")
                if phase == "partition" and (not face_ids or volume_ids):
                    raise ValueError("In-place partition requires the planned FACE IDs")
                if phase == "mesh":
                    size = review.get("target_length")
                    if not isinstance(size, (int, float)) or isinstance(size, bool) or not isfinite(size) or size <= 0:
                        raise ValueError("Mesh review requires a positive formal target length")
                detail = f"FACE {sorted(face_ids)} VOLUME {sorted(volume_ids)}"
                if merge:
                    detail = _merge_detail(merge, scopes.get("coordinates", {}))
                if sweep_records is not None and not face_ids:
                    detail = "仅纯 FE 数据库，一次直扫，不冻结源壳"
                if phase == "mesh":
                    detail += f" · 正式目标尺寸 {size:g} · " + (
                        "允许指定范围的 CPENTA" if review.get("allow_cpenta") else "仅全六面体")
                    if "topology_request" in scopes:
                        if face_ids != scopes["face_ids"] or volume_ids:
                            raise ValueError("Review the exact topology plan FACE scope")
                        request = review["topology_request"] = scopes["topology_request"]
                        values = request["params"]
                        detail += f" · 仅一次{request['label']} · deck {values['deck']}"
                        if "face_pairs" in values:
                            detail += (f" · 删除重复面 {values['face_pairs']} · 保留 {values['keep']}"
                                       f" · 容差 {values['tolerance']} · 相似度 {values['similarity']}")
                        elif "face_id" in values:
                            detail += f" · 圆面 {values['face_id']} · 每弧 {values['edges_per_cons']} 段 · 半径容差 {values['radius_tol']}%"
                        else:
                            detail += f" · 创建体域 {values['face_blocks']}"
                        detail += f" · 原生计划 {values['expected_plan_sha256'][:12]}"
                    if "property_request" in scopes:
                        if face_ids != scopes["face_ids"] or volume_ids:
                            raise ValueError("Review the exact PSOLID plan FACE scope")
                        request = review["property_request"] = scopes["property_request"]
                        detail += (f" · 仅创建 PSOLID {request['property_id']}，使用 MAT1 {request['material_id']}"
                                   "，不改变面属性或生成网格")
                    if sweep_records is not None:
                        detail += _review_sweep(review, sweep_records)
        if self.approved and self.approved["phase"] == "switch" and phase == "mesh":
            imported = tasks.get(task_id=self.import_task) if self.import_task else None
            if (not imported or imported["state"] != "succeeded"
                    or (imported["result"] or {}).get("model_after", {}).get("epoch") != model["epoch"]):
                raise ValueError("Mesh review requires the successful reviewed STEP import in this model")
            if (review.get("plan_sha256") != self.approved["plan_sha256"]
                    or review.get("plan_revision") != self.approved["plan_revision"]):
                raise ValueError("Mesh review must reference the revision used for the approved switch")
        summary = f"{review['summary']}\n{detail}"
        if phase != "finish":
            summary += f"\n计划 r{review['plan_revision']} · {review['plan_sha256'][:12]}"
            if review.get("review_image"):
                summary += f" · 图 {Path(review['review_image']).name}"
        self.pending = {**review, "review_id": str(uuid4()), "summary": summary, "model": model}
        return self.status()

    def approve(self, review_id, model):
        pending = self.pending
        if not pending or pending["review_id"] != review_id or pending["model"] != model:
            raise ValueError("The panel review is stale")
        self.pending = None
        self.approved = pending
        if pending["phase"] == "switch":
            self.new_task = self.import_task = None
        if pending["phase"] == "restore":
            self.restore_task = None
        self.last_write = None
        return pending["phase"] == "finish"

    @staticmethod
    def check_files(review):
        if _digest(Path(review["plan_path"]), 1024 * 1024) != review["plan_sha256"]:
            raise ValueError("The approved plan has changed")
        if (review.get("review_image")
                and _digest(Path(review["review_image"]), 32 * 1024 * 1024) != review["review_image_sha256"]):
            raise ValueError("The approved review image has changed")
        if review["phase"] == "switch" and (
                _digest(Path(review["step_path"])) != review["step_sha256"]
                or _digest(Path(review["export_receipt"]), 16 * 1024 * 1024) != review["export_receipt_sha256"]):
            raise ValueError("The approved STEP or export receipt has changed")
        if review["phase"] == "restore" and _digest(Path(review["checkpoint_path"]), None) != review["checkpoint_sha256"]:
            raise ValueError("The approved checkpoint has changed")

    def reconcile_restore(self, tasks, model):
        if not self.restore_task or not self.approved or self.approved.get("phase") != "restore":
            return False
        record = tasks.get(task_id=self.restore_task)
        if not record or record.get("state") != "succeeded":
            return False
        after = (record.get("result") or {}).get("model_after") or {}
        epoch = after.get("epoch")
        if (type(epoch) is not int or epoch == self.approved["model"].get("epoch")
                or model != {"epoch": epoch}):
            return False
        completed = (record.get("timing") or {}).get("completed_at_ms")
        if type(completed) is int:
            self.baseline_ms = max(self.baseline_ms, completed)
        self.pending = self.approved = None
        self.new_task = self.import_task = self.restore_task = None
        self.first_mesh_task = self.last_write = None
        return True

    def check(self, tasks, tool, params, target, model):
        if not self.guards(tool):
            return
        if tool == "script_execute":
            raise ValueError("Protected hex workflow requires scoped native write tools")
        approved = self.approved
        if self.pending or not approved or target != self.target:
            raise ValueError("Protected hex workflow requires an approved review in the bound ANSA panel")
        phase = approved["phase"]
        self.check_files(approved)
        last = self._last_write_result(tasks)
        if last and last["state"] != "succeeded":
            raise ValueError("Reconcile the previous guarded write and submit a fresh review")
        if phase == "switch":
            if tool == "model_new" and self.new_task is None and model == approved["model"]:
                backup = _file(params.get("backup_path") or "", {".ansa"})
                if params.get("preservation") == "backup" and str(backup) == approved["backup_path"]:
                    return
            if tool == "model_import" and self.new_task and not self.import_task:
                new = tasks.get(task_id=self.new_task)
                result = (new.get("result") or {}) if new else {}
                after = result.get("model_after")
                backup = result.get("backup") or {}
                backup_path = Path(backup.get("path") or "").resolve()
                source = _file(params.get("path") or "", {".step", ".stp"})
                if (new and new["state"] == "succeeded" and after and model == {"epoch": after["epoch"]}
                        and backup.get("saved") is True and backup_path == Path(approved["backup_path"])
                        and backup_path.is_file() and backup_path.stat().st_size > 0
                        and params.get("format") == "STEP" and params.get("mode") == "replace"
                        and params.get("preservation") == "discard"
                        and params.get("require_empty") is True
                        and str(source) == approved["step_path"]
                        and params.get("expected_source_sha256") == approved["step_sha256"]):
                    return
            raise ValueError("Use only the approved backed-up New followed by the exact reviewed STEP import")
        if phase == "restore":
            if model != approved["model"]:
                raise ValueError("The approved checkpoint restore is for a different model epoch")
            if self.restore_task or tool != "model_open":
                raise ValueError("Checkpoint approval permits one model_open task only")
            checkpoint = _file(params.get("path") or "", {".ansa"})
            backup = _file(params.get("backup_path") or "", {".ansa"})
            if (params.get("preservation") != "backup" or str(checkpoint) != approved["checkpoint_path"]
                    or str(backup) != approved["backup_path"] or backup.exists()
                    or params.get("expected_source_sha256") != approved["checkpoint_sha256"]):
                raise ValueError("model_open must match the approved checkpoint fingerprint and new backup path")
            return
        if model != approved["model"]:
            raise ValueError("The approved mesh/partition review is for a different model epoch")
        if phase == "mesh" and approved.get("merge_request"):
            if last or tool != "mesh_workflow" or params != approved["merge_request"]:
                raise ValueError("Approval permits only the reviewed GRID merge once")
            return
        if phase == "mesh" and approved.get("topology_request"):
            proof = approved["topology_request"]
            actual = dict(params)
            actual.pop("backup_path", None)
            if last or tool != proof["tool"] or actual != proof["params"]:
                raise ValueError("Approval permits only the exact topology plan once")
            return
        if phase == "mesh" and approved.get("property_request"):
            actual = dict(params)
            actual.pop("backup_path", None)
            if last or tool != "mesh_solid_property_apply" or actual != approved["property_request"]:
                raise ValueError("Approval permits only the exact PSOLID creation once")
            return
        if phase == "mesh" and approved.get("sweep_params"):
            if last or tool != "mesh_sweep":
                raise ValueError("A sweep approval permits one prepared sweep only; refresh the review")
            actual = dict(params)
            actual.pop("backup_path", None)  # Native preflight requires a fresh backup path.
            if (actual.pop("freeze_source", False) != approved.get("freeze_source", False)
                    or actual != approved["sweep_params"]):
                raise ValueError("Sweep differs from approved source, parameters or freeze choice")
            return
        if phase == "partition" and tool == "geometry_partition_apply":
            if last:
                raise ValueError("Each in-place cut requires a fresh review")
            for operation in approved["readback_operations"]:
                result = tasks.get(operation_id=operation)["result"]
                if result.get("plan_sha256") == params.get("expected_plan_sha256"):
                    category = "face_ids"
                    break
            else:
                raise ValueError("The native cut does not match its reviewed plan")
        elif phase == "mesh" and tool in _FACE_WRITES | _VOLUME_WRITES:
            category = "face_ids" if tool in _FACE_WRITES else "volume_ids"
            if "target_length" in params and params["target_length"] != approved["target_length"]:
                raise ValueError("Mesh request differs from the approved formal target length")
            if params.get("annular_options") and not approved.get("allow_cpenta"):
                raise ValueError("The annular fill can create CPENTA and requires explicit mixed-element approval")
        elif phase == "mesh" and tool == "mesh_freeze" and params.get("entity_type") == "FACE":
            for operation in approved["readback_operations"]:
                result = tasks.get(operation_id=operation)["result"]
                if result.get("scope_sha256") == params.get("expected_scope_sha256"):
                    affected = set((result.get("freeze_effects") or {}).get("face_ids", []))
                    if affected and affected | set(params["entity_ids"]) <= set(approved["face_ids"]):
                        return
            raise ValueError("Freeze requires a reviewed FACE scope including affected Macro faces")
        else:
            raise ValueError("Operation is outside the approved hex workflow phase")
        actual = _ids(params, category)
        if not actual or not actual <= set(approved[category]):
            raise ValueError(f"Operation exceeds approved {category}")

    def admitted(self, record):
        tool = record["task"]["tool"]
        if self.guards(tool):
            self.last_write = record["task_id"]
        if tool == "model_new":
            self.new_task = record["task_id"]
        elif tool == "model_import":
            self.import_task = record["task_id"]
        elif tool == "model_open" and self.approved and self.approved.get("phase") == "restore":
            self.restore_task = record["task_id"]
        elif tool in _FACE_WRITES | _VOLUME_WRITES | {"mesh_freeze", "mesh_sweep"} and self.first_mesh_task is None:
            self.first_mesh_task = record["task_id"]
