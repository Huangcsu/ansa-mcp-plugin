import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import hole_fill
from ansa_mcp_shared.operations import writes_model


class HoleFillTests(unittest.TestCase):
    def test_no_effect_cannot_be_reported_as_a_successful_fill(self):
        unchanged = {"rows": {("HOLE 2D", 5): {}, ("CONS", 19): {}, ("FACE", 4): {}}}
        candidates = [{
            "part_id": 4, "feature_id": 5, "face_id": 4,
            "cons_ids": [19], "hot_point_ids": [],
        }]

        with self.assertRaisesRegex(RuntimeError, "did not remove exactly the planned hole boundaries"):
            hole_fill._verify(None, 4, unchanged, unchanged, candidates)

    def test_actions_have_distinct_write_permissions(self):
        self.assertFalse(writes_model("hole_fill_plan"))
        self.assertTrue(writes_model("hole_fill_apply"))

    def test_unverified_backup_reports_possible_effects_without_calling_fill(self):
        fill = Mock()
        base = SimpleNamespace(CurrentDeck=lambda: 4, FillHoleGeom=fill)
        ansa = SimpleNamespace(base=base, mesh=object(), constants=SimpleNamespace(NASTRAN=1, ABAQUS=4))
        digest = "a" * 64
        prepared = ({}, {}, {"plan_sha256": digest, "apply_available": True})
        params = {
            "deck": 4, "part_ids": [4], "max_diameter": 10, "expected_plan_sha256": digest,
            "backup_path": "backup.ansa",
        }
        with (
            patch.dict(sys.modules, {"ansa": ansa}),
            patch.object(hole_fill, "_prepare", return_value=prepared),
            patch.object(hole_fill.native, "_backup_preflight", return_value=("backup.ansa", "source.ansa", {})),
            patch.object(hole_fill.native, "_verify_backup", side_effect=RuntimeError("database path changed")),
            patch.object(hole_fill.native, "_unconfirmed_backup", return_value={"verified": False}),
        ):
            result = hole_fill.execute(SimpleNamespace(assert_main=Mock()), "hole_fill_apply", params)

        self.assertFalse(result["ok"])
        self.assertFalse(result["api_called"])
        self.assertTrue(result["possible_effects"])
        self.assertTrue(result["recovery_required"])
        fill.assert_not_called()
