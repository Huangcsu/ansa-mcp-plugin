"""Failure-path regressions for guarded Batch Mesh Session creation."""

from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from ansa_mcp_bridge.operations import batchmesh_session_create as creation
from tests.unit.test_batchmesh_session import SessionBase
from tests.unit.test_volume_meshing import FakeState


class CreateSessionBase(SessionBase):
    def CollectEntities(self, deck, containers, entity_type, recursive=False, **_options):
        return super().CollectEntities(deck, containers, entity_type, recursive)


class CreateSessionChecks(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.base = CreateSessionBase(Path(root.name) / "input.ansa")
        self.backup = Path(root.name) / "backup.ansa"
        self.state = FakeState(self.base)
        self.base.add("ANSAPART", 7, Name="one")
        self.base.add("ANSAPART", 9, Name="two")
        self.native_members = []
        self.created = []

        batchmesh = types.SimpleNamespace(
            GetNewSession=self._create_session,
            AddPartToSession=self._add_part,
            GetSessionParameters=lambda _session, fields: {name: "default" for name in fields},
            GetPartsFromSession=lambda session: self.native_members if session._id == 1 else [],
            GetSessionsFromMeshingScenario=lambda _group: self.created,
            GetPartsFromMeshingScenario=lambda _group: [],
        )
        ansa = types.SimpleNamespace(
            base=self.base, batchmesh=batchmesh, constants=types.SimpleNamespace(NASTRAN=1),
        )
        module = patch.dict(sys.modules, {"ansa": ansa})
        module.start()
        self.addCleanup(module.stop)
        snapshot = patch.object(
            creation.native, "_capture_scope", return_value={"entities": []},
        )
        snapshot.start()
        self.addCleanup(snapshot.stop)
        self.request = {"deck": 1, "name": "Batch Test", "part_ids": [7, 9]}

    def _create_session(self, name):
        self.base.add("BATCH_MESH_SESSION_GROUP", 3, Name="Untitled")
        self.created = [
            self.base.add("BATCH_MESH_SESSION", 1, Name=name, BATCH_MESH_SESSION_GROUP=3),
            self.base.add("BATCH_MESH_SESSION", 2, Name="Default_Session", BATCH_MESH_SESSION_GROUP=3),
        ]
        return self.created[0]

    def _add_part(self, part, session):
        self.assertIs(session, self.created[0])
        if part._id == 9:
            return 0
        self.native_members.append(part)
        return 1

    def _plan(self):
        return creation.execute(self.state, "batchmesh_session_create_plan", self.request)

    def _apply(self, plan):
        return creation.execute(
            self.state, "batchmesh_session_create_apply", {
                **self.request,
                "expected_plan_sha256": plan["plan_sha256"],
                "backup_path": str(self.backup),
            },
        )

    def test_partial_assignment_reports_created_objects_and_actual_membership(self):
        result = self._apply(self._plan())
        self.assertFalse(result["ok"])
        self.assertTrue(result["recovery_required"])
        self.assertTrue(self.backup.is_file())
        self.assertEqual(result["member_part_ids"], [7])
        self.assertEqual(result["assignments"], [
            {"part_id": 7, "native_return": 1}, {"part_id": 9, "native_return": 0},
        ])
        self.assertEqual((result["session_id"], result["companion_session_id"], result["group_id"]),
                         (1, 2, 3))
        self.assertIn("readback differs", result["error"])

    def test_backup_membership_change_prevents_native_creation_and_requires_recovery(self):
        self._create_session("Existing Session")
        existing_sessions = list(self.created)
        part = self.base.GetEntity(1, "ANSAPART", 7)
        save = self.base.SaveAs

        def save_after_edit(path, silent=True):
            self.native_members.append(part)
            return save(path, silent=silent)

        self.base.SaveAs = save_after_edit
        result = self._apply(self._plan())
        self.assertFalse(result["ok"])
        self.assertFalse(result["creation_attempted"])
        self.assertEqual(self.created, existing_sessions)
        self.assertFalse(result["existing_batch_items_unchanged"])
        self.assertTrue(result["recovery_required"])
        self.assertIn("preconditions changed after backup", result["error"])
