"""Regression checks for native topology evidence and scope protection."""

from unittest import TestCase
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import native_circular, native_duplicates, native_regions


class NativeTopologyTests(TestCase):
    def test_duplicate_plan_rejects_unrestorable_visibility(self):
        args = dict(face_pairs=[[1, 2]], tolerance=0.001, similarity=99.9, keep="positive")
        with patch.object(native_duplicates, "_model_state"), patch.object(native_duplicates, "_pair_rows"), \
                patch.object(native_duplicates, "_visible_entities", return_value=[{"id": 1}]):
            with self.assertRaisesRegex(ValueError, "visible"):
                native_duplicates.plan(Mock(), Mock(), 1, args)

    def test_unmeshed_macro_blocks_region_detection(self):
        base, mesh = Mock(), Mock()
        mesh.GetMacroShells.return_value = 0
        def collect(_base, deck, owner, kind):
            return {1: Mock()} if kind == "FACE" else {}
        with patch.object(native_regions, "_collect", side_effect=collect), \
                patch.object(native_regions, "mesh_cards", return_value=Mock()):
            plan = native_regions.plan(base, mesh, 1, {"face_blocks": [[1]]})
        self.assertFalse(plan["ready"])
        self.assertIn("FACE 1 has no surface mesh", plan["errors"])
        mesh.VolumesDetect.assert_not_called()

    def test_cons_renumbering_preserves_incidence_only(self):
        before = {"face_ids": [1, 2, 3], "cons_faces": [{"cons_id": 8, "face_ids": [1, 2, 3]}]}
        after = {"face_ids": [1, 3], "cons_faces": [{"cons_id": 4, "face_ids": [1, 3]}]}
        native_duplicates._check_removal(before, after, 2)
        after["cons_faces"][0]["face_ids"] = [1]
        with self.assertRaises(RuntimeError):
            native_duplicates._check_removal(before, after, 2)

    def test_circular_readback_checks_old_cards_using_public_plan_digest(self):
        old = {"entity": {"id": 3}, "fields": {"PID": 2}}
        before = {"shell_ids": [3], "shell_sha256": native_circular._digest([old])}
        after = {"shell_ids": [1, 3], "_shell_rows": [{"entity": {"id": 1}}, old]}
        self.assertEqual(native_circular._assert_old_mesh_unchanged(before, after, "shell"), [1])
        old["fields"]["PID"] = 7
        with self.assertRaises(RuntimeError):
            native_circular._assert_old_mesh_unchanged(before, after, "shell")

    def test_open_skin_is_connected_but_not_closed(self):
        cells = {1: [1, 2, 3], 2: [1, 4, 2], 3: [2, 4, 3], 4: [3, 4, 1]}
        self.assertTrue(native_regions._surface_stats(list(cells), cells)["closed"])
        open_skin = native_regions._surface_stats([1, 2, 3], cells)
        self.assertTrue(open_skin["connected"])
        self.assertFalse(open_skin["closed"])
        self.assertEqual(open_skin["boundary_edge_count"], 3)
