import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from ansa_mcp_bridge.operations import map_block_rework as rework


def _row(kind, ident, fields, **extra):
    return {
        "entity": {"type": kind, "id": ident},
        "card_fields": list(fields),
        "fields": dict(fields),
        **extra,
    }


class MapBlockReworkTests(unittest.TestCase):
    def _membership_fixture(self):
        nodes = [
            {"id": ident, "xyz": [float(ident), 0.0, 0.0]}
            for ident in range(1, 9)
        ]
        block = {
            "volumes": [{
                "volume_id": 10,
                "part_id": 1,
                "face_ids": [1],
                "surface_shell_ids": [20],
                "caps": {
                    "master": [1],
                    "slave": [2],
                    "round": [3, 4, 5, 6],
                },
                "card": {
                    "fields": {
                        "Hexas": 1,
                        "Pentas": 0,
                        "Tetras": 0,
                        "Pyramids": 0,
                        "Polyhedrals": 0,
                        "Grids": 8,
                        "Internal grids": 4,
                    }
                },
            }],
            "surface_mesh": {
                "elements": [{"id": 20, "nodes": [1, 2, 3, 4]}],
                "nodes": nodes[:4],
            },
            "face_membership": [{"face_id": 1}],
            "cad_witness": {"source_snapshot_sha256": "cad"},
        }
        mesh_snapshot = {
            "complete": True,
            "elements": [{
                "id": 90,
                "type": "CHEXA",
                "nodes": list(range(1, 9)),
                "property_id": 12,
                "block_id": "VOLUME:10",
            }],
            "nodes": nodes,
            "ownership": {
                "origin": "native_VOLUME_membership",
                "complete": True,
            },
        }
        before_rows = {
            ("VOLUME", 10): _row("VOLUME", 10, {"PID": 12}, solid_ids=[90]),
        }
        return mesh_snapshot, block, before_rows

    def test_volume_membership_is_read_from_snapshot_not_inspection_row(self):
        mesh_snapshot, block, before_rows = self._membership_fixture()
        self.assertNotIn("solid_ids", block["volumes"][0])

        membership = rework._mesh_membership(
            mesh_snapshot, block, {10}, before_rows
        )

        self.assertEqual(membership["solid_ids"], [90])
        self.assertEqual(membership["by_volume"][10]["solid_ids"], [90])
        self.assertEqual(membership["by_volume"][10]["boundary_grid_ids"], [1, 2, 3, 4])
        self.assertEqual(membership["by_volume"][10]["internal_grid_ids"], [5, 6, 7, 8])

    def test_missing_frozen_card_is_resolved_by_direct_three_field_read(self):
        block = {
            "volumes": [{
                "volume_id": 10,
                "part_id": 1,
                "face_ids": [],
            }],
            "cad_witness": {"boundaries": []},
        }
        before_rows = {
            ("ANSAPART", 1): _row("ANSAPART", 1, {
                "Freeze": "NO", "Is Group": "NO",
            }),
            ("SOLID", 137): _row("SOLID", 137, {
                "EID": 137,
                "PID": 12,
                "FROZEN_DELETE": "NO",
                "FROZEN_ID": "NO",
            }),
        }
        membership = {
            "solid_ids": [137],
            "grid_by_id": {},
        }
        base = Mock()
        base.GetEntityCardValues.return_value = {
            "FROZEN": "NO",
            "FROZEN_DELETE": "NO",
            "FROZEN_ID": "NO",
        }
        with patch.object(rework.features, "_entity", return_value=object()):
            evidence = rework._frozen_checks(
                base, 1, block, before_rows, membership
            )

        base.GetEntityCardValues.assert_called_once_with(
            1, ANY, ("FROZEN", "FROZEN_DELETE", "FROZEN_ID")
        )
        self.assertEqual(evidence["direct_read_unfrozen_solid_ids"], [137])
        self.assertEqual(
            evidence["direct_reads"][0]["FROZEN_DELETE"], "NO"
        )
        base.GetEntityCardValues.return_value["FROZEN"] = "UNKNOWN"
        with (
            patch.object(rework.features, "_entity", return_value=object()),
            self.assertRaisesRegex(ValueError, "unknown frozen state"),
        ):
            rework._frozen_checks(base, 1, block, before_rows, membership)

    def test_after_volume_readback_uses_snapshot_membership(self):
        mesh_snapshot, block, _before_rows = self._membership_fixture()
        after = copy.deepcopy(block)
        after["volumes"][0].update({
            "caps_match_complete_boundary": True,
            "face_mesh_membership_complete": True,
            "native_mapping_status": "native_ready",
        })
        fields = after["volumes"][0]["card"]["fields"]
        fields.update({
            "Type": "Map Block",
            "State": "Ready to Mesh",
            "Status": "Unmeshed",
            "Order": "",
            "Frozen": "NO",
            "Hexas": 0,
            "Grids": 0,
            "Internal grids": 0,
        })
        after_rows = {
            ("VOLUME", 10): _row("VOLUME", 10, {"PID": 12}, solid_ids=[]),
        }

        result = rework._assert_volume_readback(block, after, after_rows)

        self.assertEqual(result[0]["state"], "Ready to Mesh")
        after_rows[("VOLUME", 10)]["solid_ids"] = [90]
        with self.assertRaisesRegex(RuntimeError, "still owns SOLID"):
            rework._assert_volume_readback(block, after, after_rows)

    def test_scope_reduction_allows_only_selected_solids_and_internal_grids(self):
        before = {
            "deck": 1,
            "cad_sha256": "a" * 64,
            "perimeters": {},
            "entities": [
                _row("ANSAPART", 1, {
                    "Mass": 9.0, "COG x": 1.0, "COG y": 2.0, "COG z": 3.0,
                    "Ixx": 1.0, "Iyy": 1.0, "Izz": 1.0, "Ixy": 0.0,
                    "Ixz": 0.0, "Iyz": 0.0, "Last Edit": "before", "Name": "P",
                }),
                _row("PSOLID", 12, {"PID": 12, "Num. Elem": 1, "Name": "solid"}),
                _row("VOLUME", 10, {
                    "Type": "Map Block", "State": "Meshed", "Status": "Meshed",
                    "Order": "1st", "Frozen": "NO", "Hexas": 1,
                    "Pentas": 0, "Tetras": 0, "Pyramids": 0, "Polyhedrals": 0,
                    "Grids": 8, "Internal grids": 4, "PID": 12,
                }, solid_ids=[90]),
                _row("SOLID", 90, {"EID": 90, "PID": 12, "FROZEN": "NO"}),
                _row("FACE", 1, {"Frozen": "NO"}, assignments={"__part__": 1}),
            ],
            "grids": [{"id": ident, "xyz": [float(ident), 0.0, 0.0]}
                      for ident in range(1, 9)],
        }
        after = copy.deepcopy(before)
        after["entities"] = [
            row for row in after["entities"]
            if row["entity"] != {"type": "SOLID", "id": 90}
        ]
        part = next(row for row in after["entities"] if row["entity"]["type"] == "ANSAPART")
        part["fields"].update({
            "Mass": 2.0, "COG x": 0.0, "Last Edit": "after",
        })
        solid = next(row for row in after["entities"] if row["entity"]["type"] == "PSOLID")
        solid["fields"]["Num. Elem"] = 0
        volume = next(row for row in after["entities"] if row["entity"]["type"] == "VOLUME")
        volume["fields"].update({
            "State": "Ready to Mesh", "Status": "Unmeshed", "Order": "",
            "Hexas": 0, "Grids": 0, "Internal grids": 0,
        })
        volume["solid_ids"] = []
        after["grids"] = after["grids"][:4]
        prepared = {
            "clean": {"deck": 1, "volume_ids": [10]},
            "part_id": 1,
            "membership": {"solid_ids": [90]},
            "classification": {"internal_grid_ids": [5, 6, 7, 8]},
        }

        result = rework._scope_reduction_audit(before, after, prepared)

        self.assertEqual(result["removed_solid_ids"], [90])
        self.assertEqual(result["removed_grid_ids"], [5, 6, 7, 8])
        changed = copy.deepcopy(after)
        changed["entities"][-1]["fields"]["Frozen"] = "YES"
        with self.assertRaisesRegex(RuntimeError, "protected entity"):
            rework._scope_reduction_audit(before, changed, prepared)

    def test_stale_plan_does_not_create_backup_or_call_native(self):
        params = {
            "deck": 1,
            "volume_ids": [10],
            "expected_plan_sha256": "b" * 64,
            "backup_path": str(Path.cwd() / "rework-backup.ansa"),
        }
        prepared = {
            "clean": {"deck": 1, "volume_ids": [10]},
            "plan_sha256": "a" * 64,
        }
        mesh = Mock()
        base = Mock()
        with patch.object(rework.native, "_backup_preflight") as backup:
            result = rework.apply_prepared(
                SimpleNamespace(assert_main=Mock()),
                base,
                mesh,
                SimpleNamespace(NASTRAN=1),
                params,
                prepared,
            )

        backup.assert_not_called()
        mesh.VolumesErase.assert_not_called()
        base.DeleteEntity.assert_not_called()
        self.assertEqual(result["status"], "stale")
        self.assertFalse(result["possible_effects"])

    def test_apply_uses_one_positional_volumes_erase_call(self):
        clean = {"deck": 1, "volume_ids": [10]}
        prepared = {
            "clean": clean,
            "context": {"epoch": 1},
            "review": {},
            "plan_sha256": "a" * 64,
        }
        params = {
            **clean,
            "expected_plan_sha256": "a" * 64,
            "backup_path": str(Path.cwd() / "rework-backup.ansa"),
        }
        volume = object()
        mesh = Mock()
        mesh.VolumesErase.return_value = 1
        base = Mock()
        observed = {
            "ok": True,
            "scope_verified": True,
            "orphan_grid_cleanup": {
                "called": False,
                "native_return": None,
            },
        }
        with (
            patch.object(rework.native, "_backup_preflight", return_value=()),
            patch.object(rework.native, "_verify_backup", return_value={"verified": True}),
            patch.object(rework, "preflight", return_value=prepared),
            patch.object(rework.features, "_entity", return_value=volume),
            patch.object(rework.guards, "_same_context"),
            patch.object(rework, "readback", return_value=observed),
        ):
            result = rework.apply_prepared(
                SimpleNamespace(assert_main=Mock()),
                base,
                mesh,
                SimpleNamespace(NASTRAN=1),
                params,
                prepared,
            )

        mesh.VolumesErase.assert_called_once()
        call = mesh.VolumesErase.call_args
        self.assertEqual(call.args, ([volume],))
        self.assertEqual(call.kwargs, {})
        base.DeleteEntity.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "succeeded")

    def test_residual_cleanup_requires_zero_element_and_engineering_references(self):
        state = SimpleNamespace(assert_main=Mock())
        current = {"entities": [
            _row("GRID", 5, {"NID": 5}),
            _row("GRID", 7, {"NID": 7}),
        ]}
        base = Mock()
        base.DeleteEntity.return_value = 0
        prepared = {
            "context": {"epoch": 1},
            "classification": {"internal_grid_ids": [5, 7]},
        }
        empty = {
            ("GRID", 5): (),
            ("GRID", 7): (),
        }
        with (
            patch.object(rework.cad_map, "_snapshot", return_value=current),
            patch.object(rework.native, "_scope_map", return_value={
                ("GRID", 5): current["entities"][0],
                ("GRID", 7): current["entities"][1],
            }),
            patch.object(rework.features, "_entity", side_effect=lambda _b, _d, _k, i: i),
            patch.object(rework, "_element_groups", return_value=empty),
            patch.object(rework, "_reference_groups", return_value={
                ("GRID", 5): (("SET", 30),),
                ("GRID", 7): (),
            }),
            patch.object(rework.guards, "_same_context"),
        ):
            with self.assertRaisesRegex(RuntimeError, "gained a reference"):
                rework._cleanup_residual_nodes(
                    state, base, 1, prepared, [5, 7]
                )
        base.DeleteEntity.assert_not_called()

        with (
            patch.object(rework.cad_map, "_snapshot", return_value=current),
            patch.object(rework.native, "_scope_map", return_value={
                ("GRID", 5): current["entities"][0],
                ("GRID", 7): current["entities"][1],
            }),
            patch.object(rework.features, "_entity", side_effect=lambda _b, _d, _k, i: i),
            patch.object(rework, "_element_groups", return_value=empty),
            patch.object(rework, "_reference_groups", return_value=empty),
            patch.object(rework.guards, "_same_context"),
        ):
            result = rework._cleanup_residual_nodes(
                state, base, 1, prepared, [5, 7]
            )

        base.DeleteEntity.assert_called_once_with(
            [5, 7], force=False, compress=False
        )
        self.assertEqual(result["native_return"], 0)


if __name__ == "__main__":
    unittest.main()
