"""Use the durable task entrance to exercise the opt-in review sequence."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from ansa_mcp_plugin.backend.scheduler import TaskScheduler
from ansa_mcp_plugin.backend.service import Service
from ansa_mcp_plugin.backend.store import BindingStore
from ansa_mcp_plugin.backend.tasks import TaskStore
from ansa_mcp_plugin.mcp.hex_workflow import HexReview
from ansa_mcp_plugin.__main__ import create_server


class HexWorkflowAdmissionTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        db = self.root / "state.sqlite3"
        scheduler = self.scheduler = TaskScheduler()
        scheduler._lock = RLock()
        scheduler._hex_workflows = {}
        scheduler.tasks = TaskStore(db)
        scheduler.store = BindingStore(db)
        self.addCleanup(scheduler.store.close)
        self.addCleanup(scheduler.tasks.close)
        scheduler.closed = scheduler.dispatch_blocked = False
        self.target = {"backend_id": "back", "instance_id": "ansa", "session_id": "cad", "generation": 1}
        self.identity = {"instance_id": "ansa", "session_id": "cad", "pid": 47, "process_start": "start"}
        self.panel = SimpleNamespace(registration=self.identity)
        scheduler.connections = {"ansa": self.panel}
        scheduler.store.record("back", "ansa", "cad", 1, "active", pid=47, process_start="start")
        scheduler.model_snapshot = lambda _: {**self.identity, "model": {**self.model, "write_enabled": True}}
        self.model = {"epoch": 1}
        self.plan = self.root / "plan.yaml"
        self.plan.write_bytes(b"plan_revision: 1\n")
        self.common = {"summary": "Review", "plan_revision": 1, "plan_path": str(self.plan),
                       "plan_sha256": sha256(self.plan.read_bytes()).hexdigest()}

    def control(self, action, review=None):
        return self.scheduler.hex_workflow(action, self.target, self.model, review)

    def submit(self, operation, tool, params):
        return self.scheduler.submit_task(tool, params, operation, self.target, self.model)

    def complete(self, record, result, state="succeeded"):
        self.scheduler.tasks.merge({"task_id": record["task_id"], "state": state, "result": result})

    @patch("ansa_mcp_plugin.backend.service.same_process_alive", return_value=True)
    def test_bound_panel_repeat_click_and_stale_review(self, _alive):
        service = Service.__new__(Service)
        service._lock, service.tasks, service.store = self.scheduler._lock, self.scheduler.tasks, self.scheduler.store
        service._hex_workflows = {}
        service.connections = self.scheduler.connections
        service.model_snapshot = self.scheduler.model_snapshot
        service.closed = service.dispatch_blocked = False
        self.scheduler = service
        service.backend_id = "back"
        service.last_error = None
        service.discover = lambda: [self.identity]
        service._connect = lambda _: self.panel
        auth = {"active": True, "backend_id": "back", "generation": 1}
        probe = {**self.identity, "main_thread": True, "model": self.model, "authorization": auth}
        replies = {"probe": probe, "authorization": auth, "backend_status": True,
                   "task_status": {"busy": False, "blocked": False}}
        self.panel.call = Mock(side_effect=lambda kind, **kw: replies[kind])
        self.control("begin")
        pending = self.control("propose", {"phase": "finish", "summary": "Finish"})
        self.assertFalse(self.control("status")["review_delivered"])
        other = Mock()
        other.call.return_value = True
        service.connections["other"] = other
        service._panel_bind("ansa")
        self.assertNotIn("hex_review", other.call.call_args.kwargs["state"])
        self.assertIsNone(service.last_error)
        self.assertEqual(service.store.current()["generation"], 1)
        self.assertEqual(self.panel.call.call_args.kwargs["state"]["hex_review"]["review_id"],
                         pending["review_id"])
        self.assertTrue(self.control("status")["review_delivered"])

        service.store.record("back", "ansa", "cad", 2, "active", pid=47, process_start="start")
        self.target = {**self.target, "generation": 2}
        service._notify_panels()
        state = self.panel.call.call_args.kwargs["state"]
        self.assertNotIn("hex_review", state)
        self.assertEqual(state["hex_review_stale"], "TARGET_CHANGED")
        self.assertEqual(self.control("status")["state"], "stale")
        with self.assertRaises(ValueError):
            self.control("propose", {**self.common, "phase": "partition", "readback_operations": ["missing"]})
        self.assertEqual(self.control("status")["state"], "planning")

    def test_reviewed_switch_and_mesh_follow_bound_epoch_and_file(self):
        # Existing tasks for other workflows continue to use ordinary admission.
        script = {"script": "pass", "allow_model_change": False}
        self.complete(self.submit("ordinary", "script_execute", script), {})
        self.control("begin")
        with self.assertRaisesRegex(ValueError, "scoped native"):
            self.submit("within", "script_execute", script)
        backup = str(self.root / "pre-switch.ansa")
        new_args = {"preservation": "backup", "backup_path": backup}
        with self.assertRaisesRegex(ValueError, "approved review"):
            self.submit("new", "model_new", new_args)

        step = self.root / "planned.step"
        step.write_bytes(b"reviewed CAD")
        digest = sha256(step.read_bytes()).hexdigest()
        receipt = self.root / "receipt.json"
        cad_plan = "b" * 64
        receipt.write_text(json.dumps({
            "ok": True, "status": "exported",
            "data": {"plan_sha256": cad_plan, "blocks": [{}, {}], "interfaces": [{}],
                     "step_readback": {"block_count": 2, "shared_face_count": 1,
                                       "shared_topology_verified": True}},
            "artifacts": [{"kind": "partitioned_step", "sha256": digest}],
        }), encoding="utf-8")
        switch = self.control("propose", {**self.common, "phase": "switch", "step_path": str(step),
                                          "export_receipt": str(receipt), "cad_plan_sha256": cad_plan,
                                          "backup_path": backup})
        with self.assertRaisesRegex(ValueError, "current bound panel"):
            self.scheduler._panel_hex_review(SimpleNamespace(registration=self.identity), switch["review_id"])
        self.scheduler._panel_hex_review(self.panel, switch["review_id"])
        imp = {"path": str(step), "format": "STEP", "mode": "replace", "preservation": "discard",
               "expected_source_sha256": digest, "require_empty": True}
        with self.assertRaisesRegex(ValueError, "backed-up New"):
            self.submit("import", "model_import", imp)
        new = self.submit("new", "model_new", new_args)
        Path(backup).write_bytes(b"preserved ANSA database")
        self.complete(new, {"model_after": {"epoch": 2}, "backup": {"path": backup, "saved": True}})
        self.model = {"epoch": 2}
        self.assertEqual(self.control("status")["state"], "awaiting_import")
        step.write_bytes(b"changed CAD")
        with self.assertRaisesRegex(ValueError, "approved STEP or export receipt has changed"):
            self.submit("import", "model_import", imp)
        step.write_bytes(b"reviewed CAD")
        self.complete(self.submit("import", "model_import", imp), {"model_after": {"epoch": 3}})
        self.model = {"epoch": 3}

        self.assertEqual(self.control("status")["state"], "awaiting_mesh_review")
        evidence = self.submit("read", "mesh_scope_read", {"entity_type": "FACE", "entity_ids": [21]})
        self.complete(evidence, {"ok": True})
        review = self.control("propose", {**self.common, "phase": "mesh", "target_length": 1.5,
                                          "readback_operations": ["read"], "face_ids": [21], "volume_ids": []})
        self.scheduler._panel_hex_review(self.panel, review["review_id"])
        with self.assertRaisesRegex(ValueError, "exceeds approved"):
            self.submit("mesh", "mesh_map_block_apply", {"face_ids": [21, 22], "target_length": 1.5})
        with self.assertRaisesRegex(ValueError, "formal target length"):
            self.submit("mesh", "mesh_map_block_apply", {"face_ids": [21], "target_length": 3.0})
        mesh = self.submit("mesh", "mesh_map_block_apply", {"face_ids": [21], "target_length": 1.5})
        with self.assertRaisesRegex(ValueError, "original model write"):
            self.control("propose", {"phase": "finish", "summary": "Finish"})
        self.complete(mesh, {"ok": False}, "failed")
        with self.assertRaisesRegex(ValueError, "fresh review"):
            self.submit("mesh-again", "mesh_map_block_apply", {"face_ids": [21], "target_length": 1.5})
        self.scheduler._hex_workflows = {}  # Simulate loss of in-memory approvals after a backend restart.
        self.assertEqual(self.control("status")["state"], "planning")
        with self.assertRaisesRegex(ValueError, "approved review"):
            self.submit("mesh-again", "mesh_map_block_apply", {"face_ids": [21], "target_length": 1.5})
        finish = self.control("propose", {"phase": "finish", "summary": "Finish"})
        self.scheduler._panel_hex_review(self.panel, finish["review_id"])
        self.assertEqual(self.control("status")["state"], "inactive")

    def test_checkpoint_restore_is_pinned_one_time_and_resets_old_scope(self):
        checkpoint = self.root / "meshed-checkpoint.ansa"
        checkpoint_bytes = b"native checkpoint with existing mesh"
        checkpoint.write_bytes(checkpoint_bytes)
        digest = sha256(checkpoint_bytes).hexdigest()
        backup = str(self.root / "before-restore.ansa")
        review_payload = {
            **self.common,
            "phase": "restore",
            "checkpoint_path": str(checkpoint),
            "checkpoint_sha256": digest,
            "backup_path": backup,
        }
        validated = HexReview(**review_payload)
        self.assertEqual(validated.checkpoint_sha256, digest)

        self.control("begin")
        review = self.control("propose", review_payload)
        for expected in (str(self.target["instance_id"]), str(self.model["epoch"]),
                         str(checkpoint), digest, backup):
            self.assertIn(expected, review["summary"])
        self.assertEqual(review["checkpoint_path"], str(checkpoint))

        checkpoint.write_bytes(b"replaced after proposal")
        with self.assertRaisesRegex(ValueError, "approved checkpoint has changed"):
            self.scheduler._panel_hex_review(self.panel, review["review_id"])
        checkpoint.write_bytes(checkpoint_bytes)
        self.scheduler._panel_hex_review(self.panel, review["review_id"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.scheduler._panel_hex_review(self.panel, review["review_id"])

        open_params = {
            "path": str(checkpoint), "preservation": "backup", "backup_path": backup,
            "expected_source_sha256": digest,
        }
        with self.assertRaisesRegex(ValueError, "fingerprint and new backup path"):
            self.submit("wrong-fingerprint", "model_open", {
                **open_params, "expected_source_sha256": "0" * 64,
            })
        checkpoint.write_bytes(b"changed after approval")
        with self.assertRaisesRegex(ValueError, "approved checkpoint has changed"):
            self.submit("changed-checkpoint", "model_open", open_params)
        checkpoint.write_bytes(checkpoint_bytes)

        prior_baseline = self.scheduler._hex_workflows[("ansa", "cad")].baseline_ms
        task = self.submit("restore-once", "model_open", open_params)
        self.complete(task, {
            "model_after": {"epoch": 2},
            "backup": {"path": backup, "saved": True},
        })
        self.model = {"epoch": 2}
        # A fresh proposal must survive the first status query after restore.
        following = self.control("propose", {"phase": "finish", "summary": "Finish"})
        status = self.control("status")
        self.assertEqual(status["state"], "pending")
        self.assertEqual(status["review_id"], following["review_id"])
        workflow = self.scheduler._hex_workflows[("ansa", "cad")]
        self.assertIsNone(workflow.approved)
        self.assertIsNone(workflow.restore_task)
        self.assertIsNone(workflow.first_mesh_task)
        self.assertGreaterEqual(workflow.baseline_ms, prior_baseline)
        self.assertTrue(self.scheduler.store.hex_workflow_enabled(("ansa", "cad")))
        with self.assertRaisesRegex(ValueError, "approved review"):
            self.submit("restore-twice", "model_open", open_params)


    def test_grid_merge_binds_readback_pair_direction_and_single_use(self):
        from ansa_mcp_plugin.mcp.hex_workflow import HexReview

        self.control("begin")
        nodes = [{"type": "GRID", "id": i, "expected_fields": {
            "CP": None, "X1": 2., "X2": 3., "X3": 4.}} for i in (11, 12)]
        request = {"action": "merge_nodes", "deck": 1, "backup_path": str(self.root / "merge.ansa"),
                   "pairs": [{"source": nodes[0], "target": nodes[1]}]}
        nodes[1]["expected_fields"]["X1"] = 2.001
        self.complete(self.submit("separate", "node_coordinates", {"deck": 1, "node_ids": [11, 12]}),
                      {"deck": 1, "nodes": [{"entity": node, "coordinates": [node["expected_fields"]["X1"], 3., 4.]}
                                            for node in nodes], "missing": []})
        with self.assertRaisesRegex(ValueError, "not coincident"):
            self.control("propose", HexReview(**self.common, phase="mesh", target_length=5,
                         merge_request=request, readback_operations=["separate"]).model_dump())
        nodes[1]["expected_fields"]["X1"] = 2.
        self.complete(self.submit("coords", "node_coordinates", {"deck": 1, "node_ids": [11, 12]}),
                      {"deck": 1, "nodes": [{"entity": node, "coordinates": [2., 3., 4.]}
                                            for node in nodes], "missing": []})
        review = HexReview(**self.common, phase="mesh", target_length=5, merge_request=request,
                           readback_operations=["coords"]).model_dump()
        pending = self.control("propose", review)
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        with self.assertRaisesRegex(ValueError, "reviewed GRID merge"):
            self.submit("reverse", "mesh_workflow", {**request, "pairs": [
                {"source": nodes[1], "target": nodes[0]}]})
        self.complete(self.submit("merge", "mesh_workflow", request), {"ok": True})
        self.assertEqual(self.control("status")["state"], "consumed")
        with self.assertRaisesRegex(ValueError, "reviewed GRID merge"):
            self.submit("repeat", "mesh_workflow", request)

    def test_free_source_approval_binds_database_restriction(self):
        from ansa_mcp_plugin.mcp.hex_workflow import HexReview

        self.control("begin")
        params = {"deck": 1, "shell_ids": [42], "steps": 2, "direction": [0, 0, 1],
                  "distance": 3.0, "property_id": 5, "expected_source_sha256": "d" * 64,
                  "require_fe_only": True}
        report = {"ok": True, "report_id": "e" * 32, "sha256": "f" * 64}
        self.complete(self.submit("prepare", "mesh_sweep_prepare", {"deck": 1}),
                      {**report, "status": "ready_for_existing_sweep"})
        self.complete(self.submit("groups", "mesh_evidence_page", {"report_id": report["report_id"]}),
                      {**report, "section": "groups",
                       "rows": [{"sweep_params": params, "estimated_solids": {"CPENTA": 0}}]})
        review = HexReview(**self.common, phase="mesh", target_length=1.5, shell_ids=[42],
                           readback_operations=["prepare", "groups"]).model_dump()
        pending = self.control("propose", review)
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        args = {**params, "backup_path": str(self.root / "sweep.ansa")}
        with self.assertRaisesRegex(ValueError, "Sweep differs"):
            self.submit("changed", "mesh_sweep", {**args, "require_fe_only": False})
        self.complete(self.submit("sweep", "mesh_sweep", args), {"ok": True})
        self.assertEqual(self.control("status")["state"], "consumed")

    def test_sweep_requires_one_owned_prepared_group(self):
        from ansa_mcp_plugin.mcp.hex_workflow import HexReview

        self.control("begin")
        params = {"deck": 1, "shell_ids": [42], "steps": 2, "direction": [0, 0, 1],
                  "distance": 3.0, "property_id": 5, "expected_source_sha256": "d" * 64}
        report = {"ok": True, "report_id": "e" * 32, "sha256": "f" * 64}
        self.complete(self.submit("prepare", "mesh_sweep_prepare", {"deck": 1}),
                      {**report, "status": "ready_for_existing_sweep"})
        self.complete(self.submit("groups", "mesh_evidence_page", {"report_id": report["report_id"]}),
                      {**report, "section": "groups",
                       "rows": [{"sweep_params": params, "estimated_solids": {"CPENTA": 2}}]})
        for face in (21, 22):
            scope = {"deck": 1, "entity_type": "FACE", "entity_ids": [face]}
            self.complete(self.submit(str(face), "mesh_scope_read", scope),
                          {"ok": True, "macros": [{"primary": True, "face_ids": [face],
                                                   "shell_ids": [42] if face == 21 else [43]}]})
        review = HexReview(**self.common, phase="mesh", target_length=1.5, face_ids=[21],
                           shell_ids=[42], readback_operations=["prepare", "groups", "21"]).model_dump()
        with self.assertRaisesRegex(ValueError, "CPENTA"):
            self.control("propose", review)
        review["allow_cpenta"] = True
        with self.assertRaisesRegex(ValueError, "FACE Macros"):
            self.control("propose", {**review, "face_ids": [22],
                                     "readback_operations": ["prepare", "groups", "22"]})
        pending = self.control("propose", review)
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        args = {**params, "backup_path": str(self.root / "sweep.ansa")}
        with self.assertRaisesRegex(ValueError, "Sweep differs"):
            self.submit("changed", "mesh_sweep", {**args, "freeze_source": True})
        self.complete(self.submit("sweep", "mesh_sweep", args), {"ok": True})
        self.assertEqual(self.control("status")["state"], "consumed")
        with self.assertRaisesRegex(ValueError, "one prepared sweep"):
            self.submit("repeat", "mesh_sweep", args)

    def test_topology_review_binds_exact_pairs_and_parameters_once(self):
        self.control("begin")
        params = dict(deck=1, face_pairs=[[21, 23]], tolerance=0.001, similarity=99.9, keep="positive")
        plan = self.submit("pair-plan", "geometry_remove_double_plan", params)
        self.complete(plan, {"ok": True, "apply_available": True, "review_face_ids": [21, 23], "plan_sha256": "a" * 64})
        review = {**self.common, "phase": "mesh", "volume_ids": [], "target_length": 5,
                  "readback_operations": ["pair-plan"]}
        with self.assertRaisesRegex(ValueError, "exact topology"):
            self.control("propose", {**review, "face_ids": [21]})
        pending = self.control("propose", {**review, "face_ids": [21, 23]})
        self.assertIn("positive", pending["summary"])
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        request = {**params, "backup_path": "new.ansa", "expected_plan_sha256": "a" * 64}
        with self.assertRaisesRegex(ValueError, "exact topology"):
            self.submit("other-side", "geometry_remove_double_apply", {**request, "keep": "negative"})
        self.complete(self.submit("remove", "geometry_remove_double_apply", request), {"ok": True})
        with self.assertRaisesRegex(ValueError, "exact topology"):
            self.submit("repeat", "geometry_remove_double_apply", request)

    def test_property_review_binds_material_and_does_not_authorize_mesh(self):
        self.control("begin")
        params = {"deck": 1, "property_id": 12, "material_id": 7, "face_ids": [21]}
        plan = self.submit("prop-plan", "mesh_solid_property_plan", params)
        self.complete(plan, {"plan_sha256": "a" * 64})
        pending = self.control("propose", {**self.common, "phase": "mesh", "face_ids": [21],
                               "volume_ids": [], "target_length": 5, "readback_operations": ["prop-plan"]})
        self.assertIn("PSOLID 12", pending["summary"])
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        request = {**params, "backup_path": "new.ansa", "expected_plan_sha256": "a" * 64}
        with self.assertRaisesRegex(ValueError, "PSOLID"):
            self.submit("wrong-mid", "mesh_solid_property_apply", {**request, "material_id": 8})
        with self.assertRaisesRegex(ValueError, "PSOLID"):
            self.submit("wrong-mesh", "mesh_map_block_apply", {"face_ids": [21]})
        self.complete(self.submit("approved-prop", "mesh_solid_property_apply", request), {"ok": True})
        with self.assertRaisesRegex(ValueError, "PSOLID"):
            self.submit("repeat-prop", "mesh_solid_property_apply", request)

    def test_in_place_review_admits_only_one_matching_native_plan(self):
        self.control("begin")
        native_hash = "a" * 64
        plan = self.submit("native-plan", "geometry_partition_plan", {"face_ids": [21]})
        self.complete(plan, {"plan_sha256": native_hash})
        review = {**self.common, "phase": "partition", "face_ids": [21], "volume_ids": [],
                  "readback_operations": ["native-plan"]}
        self.model = {"epoch": 2}
        with self.assertRaisesRegex(ValueError, "evidence is stale"):
            self.control("propose", review)
        self.model = {"epoch": 1}
        pending = self.control("propose", review)
        self.scheduler._panel_hex_review(self.panel, pending["review_id"])
        self.model = {"epoch": 2}
        self.assertEqual(self.control("status")["state"], "stale")
        self.model = {"epoch": 1}
        with self.assertRaisesRegex(ValueError, "does not match its reviewed plan"):
            self.submit("cut", "geometry_partition_apply", {"expected_plan_sha256": "b" * 64, "face_ids": [21]})
        args = {"expected_plan_sha256": native_hash, "face_ids": [21]}
        self.complete(self.submit("cut", "geometry_partition_apply", args), {})
        with self.assertRaisesRegex(ValueError, "Each in-place cut requires a fresh review"):
            self.submit("repeated-cut", "geometry_partition_apply", args)


class HexWorkflowContractTests(TestCase):
    def test_public_schema_exposes_checkpoint_restore_and_open_fingerprint(self):
        async def list_tools():
            return await create_server(object()).list_tools()

        tools = {tool.name: tool for tool in asyncio.run(list_tools())}
        hex_schema = tools["ansa_hex_workflow"].inputSchema
        open_schema = tools["ansa_model_open"].inputSchema
        review = hex_schema["$defs"]["HexReview"]["properties"]
        self.assertIn("restore", review["phase"]["enum"])
        self.assertIn("checkpoint_path", review)
        self.assertIn("checkpoint_sha256", review)
        self.assertIn("backup_path", review)
        self.assertIn("expected_source_sha256", open_schema["properties"])
