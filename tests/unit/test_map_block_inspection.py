"""Native state is not a successful Map result; freshness covers actual mesh."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import map_block_inspection as operation


class Entity:
    def __init__(self, kind, ident): self.kind, self._id = kind, ident
    def ansa_type(self, deck): return self.kind


class MapBlockInspectionTests(unittest.TestCase):
    def setUp(self):
        self.faces = [Entity("FACE", i) for i in (1, 2, 3)]
        self.volume = Entity("VOLUME", 1)
        self.part = Entity("ANSAPART", 2)
        self.state = SimpleNamespace(assert_main=Mock())
        self.fields = {"Type": "Map Block", "State": "Ready to Mesh", "Status": "Unmeshed", "PID": 3}
        self.caps = {"master": [self.faces[0]], "slave": [self.faces[1]], "round": [self.faces[2]]}
        self.mesh = SimpleNamespace(GetVolumeBoundary=Mock(return_value=self.faces), GetMapVolumeBoundaries=Mock(side_effect=lambda v: self.caps))
        self.base = SimpleNamespace(CurrentDeck=lambda: 1, GetEntityPart=lambda e: self.part,
                                    CollectEntities=lambda d, v, k: self.faces,
                                    GetEntityCardValues=lambda d, e, f: {"__id__": e._id, "__type__": e.kind})
        self.xyz = [0., 0., 0.]
        membership = [{"face_id": i, "macro_shell_ids": [100+i], "membership_complete": True} for i in (1, 2, 3)]
        patches = [
            patch.object(operation.catalog, "_get_entity", return_value=(self.volume, {"type": "VOLUME", "id": 1})),
            patch.object(operation.guards, "_read_full_card", side_effect=lambda *a, **k: {"entity": {"type": "VOLUME", "id": 1}, "fields": copy.deepcopy(self.fields)}),
            patch.object(operation.structured_boundary, "capture_membership", return_value=(membership, {})),
            patch.object(operation.native, "_read_elements", return_value=[{"id": 101, "type": "CQUAD4", "nodes": [1, 2, 3, 4], "property_id": 1}]),
            patch.object(operation.native, "_read_grids", side_effect=lambda *a: [{"id": 1, "xyz": list(self.xyz)}]),
            patch.object(operation.features, "_witness", return_value=({"source_snapshot_sha256": "a"*64}, {})),
            patch.object(operation.features, "_context", return_value={"epoch": 1}),
        ]
        for item in patches:
            item.start(); self.addCleanup(item.stop)

    def capture(self):
        return operation.capture(self.state, self.base, self.mesh, SimpleNamespace(NASTRAN=1), 1, [1])

    def test_native_ready_requires_complete_disjoint_caps_but_grants_no_write(self):
        result = self.capture()
        self.assertEqual(result["summary"]["native_ready_count"], 1)
        self.assertTrue(result["volumes"][0]["caps_match_complete_boundary"])
        self.assertFalse(result["usable_for_mutation"])
        self.assertTrue(result["fill_diagnosis"]["read_only"])
        self.assertFalse(result["summary"]["fill_support"]["writes_model"])
        self.caps["round"] = []
        incomplete = self.capture()
        self.assertEqual(incomplete["summary"]["native_ready_count"], 0)
        self.assertEqual(incomplete["summary"]["incomplete_count"], 1)
        self.caps["round"] = [self.faces[0]]
        self.assertEqual(self.capture()["summary"]["native_ready_count"], 0)

    def test_non_mappable_native_success_remains_non_mappable(self):
        self.fields["State"] = "Non Mappable"
        self.caps = {k: [] for k in self.caps}
        result = self.capture()
        self.assertEqual(result["summary"]["native_non_mappable_count"], 1)
        self.assertEqual(result["summary"]["native_ready_count"], 0)

    def test_same_count_same_epoch_node_change_invalidates_evidence(self):
        result = self.capture()
        operation.validate_report(self.state, self.base, self.mesh, SimpleNamespace(NASTRAN=1), 1, "mesh_map_block_inspect", result)
        self.xyz[0] = .1
        with self.assertRaisesRegex(ValueError, "stale"):
            operation.validate_report(self.state, self.base, self.mesh, SimpleNamespace(NASTRAN=1), 1, "mesh_map_block_inspect", result)

    def test_wrong_volume_type_and_boundary_disagreement_are_rejected(self):
        self.fields["Type"] = "Map"
        with self.assertRaisesRegex(ValueError, "Map Block"):
            self.capture()
        self.fields["Type"] = "Map Block"
        self.mesh.GetVolumeBoundary.return_value = self.faces[:-1]
        with self.assertRaisesRegex(ValueError, "membership"):
            self.capture()


    def test_four_volume_composite_caps_keep_annular_route_as_candidate(self):
        volumes = []
        for volume_id in (1, 2, 3, 4):
            face_ids = [volume_id * 10 + i for i in range(1, 8)]
            volumes.append({
                "volume_id": volume_id,
                "face_ids": face_ids,
                "caps": {
                    "master": face_ids[:2],
                    "slave": face_ids[2:3],
                    "round": face_ids[3:],
                },
                "caps_match_complete_boundary": True,
                "native_mapping_status": "native_ready",
                "face_mesh_membership_complete": True,
                "solid_ids": [],
                "card": {"fields": {
                    "State": "Ready to Mesh",
                    "Status": "Unmeshed",
                    "Frozen": "NO",
                }},
            })

        result = operation._fill_diagnosis(volumes)

        self.assertEqual(result["summary"]["composite_caps_candidate_count"], 4)
        self.assertEqual(result["summary"]["native_state_rejected_count"], 0)
        self.assertEqual(
            result["summary"]["route_candidates"],
            ["ansa_mesh_map_block_fill:volume_ids+annular_options"],
        )
        self.assertTrue(all(
            row["status"] == "specialized_route_candidate"
            for row in result["fill_support"]
        ))
        composite = next(
            row for row in result["fill_support"]
            if row["shape"] == "composite_caps_candidate"
        )
        self.assertEqual(
            composite["route_reason_codes"],
            ["ANNULAR_OPTIONS_AND_SCOPE_PREFLIGHT_REQUIRED"],
        )
        self.assertTrue(all(
            not row["writes_model"] and not row["preflight_evaluated"]
            for row in result["fill_support"]
        ))

    def test_composite_caps_outside_four_volume_scope_are_not_called_blocked(self):
        volumes = [{
            "volume_id": 8,
            "face_ids": [1, 2, 3, 4, 5, 6, 7],
            "caps": {
                "master": [1, 2],
                "slave": [3],
                "round": [4, 5, 6, 7],
            },
            "caps_match_complete_boundary": True,
            "native_mapping_status": "native_ready",
            "face_mesh_membership_complete": True,
            "solid_ids": [],
            "card": {"fields": {
                "State": "Ready to Mesh",
                "Status": "Unmeshed",
                "Frozen": "NO",
            }},
        }]

        result = operation._fill_diagnosis(volumes)

        row = result["fill_support"][0]
        self.assertEqual(row["shape"], "composite_caps_candidate")
        self.assertEqual(row["status"], "specialized_route_out_of_scope")
        self.assertNotEqual(row["status"], "blocked")
        self.assertEqual(row["native_state_reason_codes"], [])

        tiled = dict(volumes[0], face_ids=list(range(1, 11)), caps={
            "master": [1, 5], "slave": [3, 6], "round": [2, 4, 7, 8, 9, 10]})
        candidate = operation._fill_diagnosis([tiled])["fill_support"][0]
        self.assertEqual(candidate["route_candidates"], ["ansa_mesh_map_block_fill:volume_id"])
        self.assertFalse(candidate["preflight_evaluated"])

        single_caps = dict(volumes[0], caps={"master": [1], "slave": [3], "round": [2, 4, 5, 6, 7]})
        row = operation._fill_diagnosis([single_caps])["fill_support"][0]
        self.assertEqual(row["shape"], "unsupported_shape")
        self.assertEqual(row["shape_reason_codes"], ["UNSUPPORTED_CAP_SHAPE"])


if __name__ == "__main__": unittest.main()
