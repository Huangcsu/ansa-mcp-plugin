"""Targeted checks for existing Batch Mesh Session parameter access."""

import asyncio
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from ansa_mcp_bridge.operations import batchmesh_session as session
from ansa_mcp_bridge.operations import entity_catalog as catalog
from ansa_mcp_plugin.mcp import batchmesh_session as session_mcp
from ansa_mcp_plugin.mcp.schemas import ToolResult
from tests.unit.test_entity_catalog import FakeBase
from tests.unit.test_volume_meshing import FakeState


class SessionBase(FakeBase):
    def __init__(self, current):
        super().__init__()
        self.current = Path(current)
        self.current.write_bytes(b"current model")
        self.save_calls = []

    def DataBaseName(self):
        return str(self.current)

    def SaveAs(self, path, silent=True):
        self.save_calls.append((path, silent))
        Path(path).write_bytes(b"verified backup")
        return 0


class FakeBatchMesh:
    def __init__(self, session_entity, parts, parameters):
        self.session_entity = session_entity
        self.parts = list(parts)
        self.parameters = deepcopy(parameters)
        self.read_calls = []
        self.set_calls = []
        self.failure = None

    def GetPartsFromSession(self, session_entity):
        self.assert_session(session_entity)
        return list(self.parts)

    def GetSessionParameters(self, session_entity, fields):
        self.assert_session(session_entity)
        self.read_calls.append(tuple(fields))
        result = {}
        for name in fields:
            value = self.parameters[name]
            if name in session.REPEATED_PARAMETERS and type(value) is list and len(value) == 1:
                value = value[0]
            result[name] = deepcopy(value)
        return result

    def SetSessionParameters(self, session_entity, fields):
        self.assert_session(session_entity)
        self.set_calls.append(deepcopy(fields))
        for index, (name, value) in enumerate(fields.items()):
            if self.failure == "partial" and index == 1:
                return 1
            self.parameters[name] = deepcopy(value)
        if self.failure == "exception":
            raise RuntimeError("native write failed after a partial update")
        return 1 if self.failure == "return" else 0

    def assert_session(self, value):
        if value is not self.session_entity:
            raise RuntimeError("operation used a different Session entity")


class BatchMeshSessionChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = SessionBase(self.root / "input.ansa")
        self.part = self.base.add("ANSAPART", 7, Name="target")
        self.grid = self.base.add("GRID", 1, NID=1, X1=0.0)
        self.session_entity = self.base.add(
            "BATCH_MESH_SESSION", 3, Name="existing session", Notes="keep"
        )
        self.parameters = {
            "bm_features_handling": "Keep",
            "existing_mesh_treatment": "Freeze",
            "element_type": "Mixed",
            "target_element_length": "10",
            "macro_perimeters": "Automatically",
            "orientation_definition": "Global",
            "recognize_holes_2d": "true",
            "treat_holes_2d": "true",
            "recognize_holes_3d": "false",
            "treat_holes_3d": "false",
            "treat_fillets": "false",
            "treat_chamfers": "false",
            "rule_hole_2d": ["shape=round", "diameter<20"],
            "treatment_hole_2d": ["nodes||16"],
            "rule_hole_3d": ["default = true || active = true || treatment = 8"],
            "treatment_hole_3d": ["8 || defeaturing = false || nodes_number = true || number_value = 16"],
            "rule_fillet": ["radius<3"],
            "treatment_fillet": ["rows||2"],
            "rule_chamfer": ["width<2"],
            "treatment_chamfer": ["split||false"],
            "treat_flanges_2d": "false",
            "rule_flange_2d": ["default = true || active = true || width = none || treatment = 5"],
            "treatment_flange_2d": ["5 || name = none || length = false || rows_option = off"],
            "treat_stamps": "false",
            "stamps_apply_dm_representation": "off",
            "rule_stamp": ["default = true || active = true || treatment = 6"],
            "treatment_stamp": ["6 || name = none || defeaturing = false || rows_option = auto"],
            "treat_special_perimeters": "false",
            "rule_special_perimeter": ["default = true || type = none || treatment = 10"],
            "treatment_special_perimeter": ["10 || name = none || zones_number = 2 || zones_number = 2"],
        }
        self.batchmesh = FakeBatchMesh(
            self.session_entity, [self.part], self.parameters
        )
        ansa = types.ModuleType("ansa")
        ansa.base = self.base
        ansa.batchmesh = self.batchmesh
        ansa.constants = types.SimpleNamespace(NASTRAN=1)
        self.ansa = ansa
        module_patch = patch.dict(sys.modules, {"ansa": ansa})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        self.state = FakeState(self.base)

        def capture_scope(base, deck):
            return {
                "complete": True,
                "deck": deck,
                "entities": [
                    {
                        "entity": catalog._entity_reference(base, deck, entity),
                        "card_fields": list(entity.fields),
                        "fields": deepcopy(entity.fields),
                    }
                    for entity in base.entities.values()
                ],
            }

        scope_patch = patch.object(session.native, "_capture_scope", side_effect=capture_scope)
        scope_patch.start()
        self.addCleanup(scope_patch.stop)
        self.common = {"deck": 1, "session_id": 3}
        self.update = {
            "rule_hole_2d": ["shape=round||diameter<20"],
            "treatment_hole_2d": ["nodes||32"],
        }

    def run_operation(self, tool, params):
        return session.execute(self.state, tool, params)

    def plan(self):
        return self.run_operation(
            "batchmesh_session_plan", {**self.common, "parameters": self.update}
        )

    def apply(self, plan):
        return self.run_operation(
            "batchmesh_session_apply",
            {
                **self.common,
                "parameters": self.update,
                "expected_plan_sha256": plan["plan_sha256"],
                "backup_path": str(self.root / "backup.ansa"),
            },
        )

    def test_read_and_plan_are_read_only_and_preserve_native_value_types(self):
        read = self.run_operation(
            "batchmesh_session_read",
            {
                **self.common,
                "fields": ["bm_features_handling", "treatment_hole_2d"],
            },
        )
        self.assertIs(type(read["parameters"]["treatment_hole_2d"]), str)
        plan = self.plan()
        self.assertIs(type(plan["original_parameters"]["treatment_hole_2d"]), str)
        self.assertEqual(plan["member_part_ids"], [7])
        self.assertEqual(self.batchmesh.set_calls, [])
        self.assertEqual(self.base.save_calls, [])

    def test_apply_normalizes_single_item_read_and_preserves_scope_and_members(self):
        result = self.apply(self.plan())
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(self.batchmesh.set_calls[-1]["treatment_hole_2d"], ["nodes||32"])
        self.assertEqual(result["requested_readback"]["treatment_hole_2d"], "nodes||32")
        self.assertTrue(result["parameters_verified"])
        self.assertTrue(result["scope_verified"])
        self.assertEqual(result["member_part_ids_after"], [7])
        self.assertFalse(result["mesh_generated"])

    def test_stale_plan_rejects_before_backup_or_native_call(self):
        plan = self.plan()
        self.batchmesh.parameters["element_type"] = "Quad"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.apply(plan)
        self.assertEqual(self.base.save_calls, [])
        self.assertEqual(self.batchmesh.set_calls, [])

    def test_unreadable_member_scope_is_not_reported_as_empty(self):
        self.batchmesh.GetPartsFromSession = lambda session_entity: None
        with self.assertRaisesRegex(RuntimeError, "member scope is unreadable"):
            self.plan()
        self.assertEqual(self.base.save_calls, [])
        self.assertEqual(self.batchmesh.set_calls, [])

    def test_scope_change_during_backup_rejects_before_parameter_write(self):
        plan = self.plan()
        save = self.base.SaveAs
        def changed_backup(path, silent=True):
            status = save(path, silent=silent)
            self.grid.fields["X1"] = 9.0
            return status
        self.base.SaveAs = changed_backup
        result = self.apply(plan)
        self.assertFalse(result["ok"])
        self.assertFalse(result["api_called"])
        self.assertEqual(self.batchmesh.set_calls, [])
        self.assertIn("preconditions changed after backup", result["error"])

    def test_partial_failure_returns_receipt_and_readback_evidence(self):
        self.batchmesh.failure = "partial"
        result = self.apply(self.plan())
        self.assertFalse(result["ok"])
        self.assertEqual(result["native_return"], 1)
        self.assertTrue(result["api_called"])
        self.assertTrue(result["recovery_required"])
        self.assertEqual(result["requested_readback"]["rule_hole_2d"], "shape=round||diameter<20")
        self.assertIn("SetSessionParameters returned 1", result["error"])

    def test_successful_native_status_is_rejected_when_readback_differs(self):
        self.batchmesh.SetSessionParameters = lambda session_entity, fields: 0
        result = self.apply(self.plan())
        self.assertFalse(result["ok"])
        self.assertEqual(result["native_return"], 0)
        self.assertTrue(result["api_called"])
        self.assertFalse(result["parameters_verified"])
        self.assertTrue(result["recovery_required"])
        self.assertIn("readback differs", result["error"])

    def test_round_hole_update_rejects_changed_fillet_treatment_after_renumbering(self):
        self.batchmesh.parameters.update({
            "rule_hole_2d": "default = true || treatment = 2",
            "treatment_hole_2d": "2 || name = none || number_value = auto",
            "rule_fillet": "default = true || radius = none || treatment = 3",
            "treatment_fillet": "3 || name = none || rows_number = 4",
        })
        request = {**self.common, "round_hole_nodes": 18}
        plan = self.run_operation("batchmesh_session_plan", request)
        native_set = self.batchmesh.SetSessionParameters

        def changed_fillet(entity, parameters):
            result = native_set(entity, parameters)
            self.batchmesh.parameters.update({
                "rule_fillet": "default = true || radius = none || treatment = 4",
                "treatment_fillet": "4 || name = none || rows_number = 6",
            })
            return result

        self.batchmesh.SetSessionParameters = changed_fillet
        result = self.run_operation("batchmesh_session_apply", {
            **request,
            "expected_plan_sha256": plan["plan_sha256"],
            "backup_path": str(self.root / "round-hole-backup.ansa"),
        })
        self.assertFalse(result["ok"])
        self.assertTrue(result["parameters_verified"])
        self.assertTrue(result["recovery_required"])
        self.assertIn("unrequested rule/Treatment changed: fillet", result["errors"])

    def test_round_hole_zone_update_preserves_existing_node_setting(self):
        self.batchmesh.parameters.update({
            "rule_hole_2d": "default = true || treatment = 2",
            "treatment_hole_2d": "2 || name = none || number_value = auto",
        })
        original = self.run_operation("batchmesh_session_plan", {**self.common, "round_hole_nodes": 18})
        self.batchmesh.parameters.update(original["requested_parameters"])

        request = {**self.common, "round_hole_zone_widths": [2, 3]}
        plan = self.run_operation("batchmesh_session_plan", request)
        result = self.run_operation("batchmesh_session_apply", {
            **request,
            "expected_plan_sha256": plan["plan_sha256"],
            "backup_path": str(self.root / "washer-backup.ansa"),
        })

        self.assertTrue(result["ok"], result["error"])
        first = result["parameters_after"]["treatment_hole_2d"][1]
        self.assertIn("number_value = 18", first)
        self.assertIn("zones = true", first)
        self.assertIn("specific_zones = width = 2.0,width = 3.0", first)
        self.assertEqual(result["parameters_after"]["treatment_hole_2d"][0], "2 || name = none || number_value = auto")

    def test_diameter_rules_replace_only_managed_rows_and_preserve_order(self):
        default_rule = "default = true || treatment = 2"
        manual_rule = "default = false || shape = Round || diam_or_size = 30-40 || treatment = 8"
        self.batchmesh.parameters.update({
            "rule_hole_2d": [manual_rule, default_rule],
            "treatment_hole_2d": ["2 || name = none || number_value = auto", "8 || name = manual || number_value = 18"],
        })
        tiers = [{"min_diameter": 5, "max_diameter": 10, "nodes": 12, "zone_widths": [1]},
                 {"min_diameter": 10, "max_diameter": 14, "nodes": 20}]
        initial = self.run_operation("batchmesh_session_plan", {**self.common, "round_hole_diameter_rules": tiers})
        self.batchmesh.parameters.update(initial["requested_parameters"])
        request = {**self.common, "round_hole_diameter_rules": list(reversed(tiers))}
        plan = self.run_operation("batchmesh_session_plan", request)
        result = self.run_operation("batchmesh_session_apply", {
            **request, "expected_plan_sha256": plan["plan_sha256"],
            "backup_path": str(self.root / "tier-backup.ansa"),
        })
        self.assertTrue(result["ok"], result["error"])
        observed = result["parameters_after"]
        first, second, manual, default = observed["rule_hole_2d"]
        self.assertIn("diam_or_size = 10.0-14.0", first)
        self.assertIn("diam_or_size = 5.0-10.0", second)
        self.assertEqual([manual, default], [manual_rule, default_rule])
        self.assertIn("number_value = 20", observed["treatment_hole_2d"][0])
        self.assertIn("specific_zones = width = 1.0", observed["treatment_hole_2d"][1])

    def test_fillet_default_rows_keep_a_shared_filtered_treatment(self):
        filtered_rule = "default = false || radius = 1-2 || treatment = 3"
        existing_treatment = "3 || name = manual || defeaturing = false || rows_number = 2"
        self.batchmesh.parameters.update({
            "rule_fillet": [filtered_rule, "default = true || active = false || treatment = 3"],
            "treatment_fillet": existing_treatment,
        })
        plan = self.run_operation("batchmesh_session_plan", {**self.common, "fillet_rows": 4})
        rules = plan["requested_parameters"]["rule_fillet"]
        treatments = plan["requested_parameters"]["treatment_fillet"]
        self.assertEqual(rules, [filtered_rule, "default = true || active = true || treatment = 4"])
        self.assertEqual(treatments[0], existing_treatment)
        self.assertIn("rows_option = specific", treatments[1])
        self.assertIn("rows_number = 4", treatments[1])

    def test_chamfer_defeaturing_updates_default_and_preserves_a_shared_filtered_treatment(self):
        filtered_rule = "default = false || active = true || width = 1-2 || treatment = 4"
        old_treatment = "4 || name = manual || defeaturing = true || defeaturing_option = off"
        for mode in ("sharpen", "split"):
            with self.subTest(mode=mode):
                self.batchmesh.parameters.update({
                    "rule_chamfer": [filtered_rule, "default = true || active = true || treatment = 4"],
                    "treatment_chamfer": old_treatment,
                })
                request = {**self.common, f"chamfer_{mode}": True}
                plan = self.run_operation("batchmesh_session_plan", request)
                actual = self.run_operation("batchmesh_session_apply", {
                    **request, "expected_plan_sha256": plan["plan_sha256"],
                    "backup_path": str(self.root / f"{mode}-backup.ansa"),
                })
                self.assertTrue(actual["ok"], actual["error"])
                after = actual["parameters_after"]
                self.assertEqual(after["treat_chamfers"], "true")
                self.assertEqual(after["rule_chamfer"], [filtered_rule, "default = true || active = true || treatment = 5"])
                new_treatment = old_treatment.replace("4 ||", "5 ||").replace("off", mode)
                self.assertEqual(after["treatment_chamfer"], [old_treatment, new_treatment])
                with self.assertRaisesRegex(ValueError, "mutually exclusive"):
                    self.run_operation("batchmesh_session_plan", {**request, "chamfer_off": True})
        with self.assertRaisesRegex(ValueError, "mutually exclusive"):
            self.run_operation("batchmesh_session_plan", {**self.common, "chamfer_sharpen": True, "chamfer_split": True})

    def test_hole_3d_updates_only_equivalent_range_and_preserves_shared_native_treatment(self):
        original = session._compound_line({
            **session.STRAIGHT_THROUGH_HOLE_FILTER, "diameter": "7.-9.", "treatment": "8",
        })
        other = "default = false || active = true || diameter = 11.-13. || treatment = 8"
        self.batchmesh.parameters["rule_hole_3d"][:0] = [original, other]
        request = {
            **self.common,
            "hole_3d_diameter_rules": [{
                "min_diameter": 7, "max_diameter": 9, "nodes": 12, "zone_widths": [1.0, 1.5],
            }],
        }
        plan = self.run_operation("batchmesh_session_plan", request)
        result = self.run_operation("batchmesh_session_apply", {
            **request, "expected_plan_sha256": plan["plan_sha256"],
            "backup_path": str(self.root / "hole-3d-backup.ansa"),
        })
        self.assertTrue(result["ok"], result["error"])
        after = result["parameters_after"]
        rules, treatments = session._rule_group(after, "hole_3d")
        self.assertEqual(len(rules), 3)
        self.assertEqual(rules[1][2], other)
        self.assertEqual(rules[2][0], "8")
        self.assertEqual(treatments["8"][0]["number_value"], "16")
        self.assertEqual(rules[0][1]["name"], "none")
        self.assertEqual(rules[0][1]["straight"], "true")
        self.assertEqual(rules[0][1]["blind"], "false")
        fields = treatments[rules[0][0]][0]
        self.assertEqual(fields["number_value"], "12")
        self.assertEqual(fields["specific_zones"], "width = 1.0,width = 1.5")
        self.assertEqual(after["treat_holes_3d"], "true")
        self.assertEqual(after["recognize_holes_3d"], "false")

    def test_hole_3d_diameter_rules_respect_remaining_session_capacity(self):
        self.batchmesh.parameters["rule_hole_3d"].insert(
            0, "default = false || active = true || name = original || treatment = 8",
        )
        tiers = [
            {"min_diameter": 2 * index, "max_diameter": 2 * index + 1, "nodes": 12}
            for index in range(127)
        ]
        request = {**self.common, "hole_3d_diameter_rules": tiers}
        with self.assertRaisesRegex(ValueError, "capacity remaining"):
            self.run_operation("batchmesh_session_plan", request)
        plan = self.run_operation("batchmesh_session_plan", {**request, "hole_3d_diameter_rules": tiers[:-1]})
        self.assertEqual(len(plan["requested_parameters"]["rule_hole_3d"]), 128)

    def test_flange_width_rules_build_exclusive_controls_and_preserve_default(self):
        self.batchmesh.parameters.update({
            "rule_hole_2d": ["default = true || treatment = 1"],
            "treatment_hole_2d": ["1 || name = none"],
            "rule_fillet": ["default = true || treatment = 2"],
            "treatment_fillet": ["2 || name = none"],
            "rule_chamfer": ["default = true || treatment = 4"],
            "treatment_chamfer": ["4 || name = none"],
        })
        request = {**self.common, "flange_2d_rules": [
            {"min_width": 2, "max_width": 4, "rows": 3},
            {"min_width": 5, "max_width": 8, "target_length": 1.25},
        ]}
        plan = self.run_operation("batchmesh_session_plan", request)
        actual = plan["requested_parameters"]
        rows, length, default = actual["treatment_flange_2d"]
        self.assertIn("rows_option = number || rows_number = 3", rows)
        self.assertIn("length = true || length_value = 1.25", length)
        self.assertIn("rows_option = off", length)
        self.assertEqual(default, self.parameters["treatment_flange_2d"][0])
        self.assertIn("width = 2.0-4.0", actual["rule_flange_2d"][0])
        request["flange_2d_rules"][0]["target_length"] = 1.25
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.run_operation("batchmesh_session_plan", request)

    def test_special_perimeter_preserves_and_updates_identical_native_duplicate_fields(self):
        source = self.parameters
        updated = session._sharp_perimeter_parameters(source, {
            "max_length": 2.0, "zones": {"first_height": .4, "growth_factor": 1.5, "layers": 3},
        })
        new, default = updated["treatment_special_perimeter"]
        self.assertEqual(new.count("zones_number = 3"), 2)
        self.assertEqual(default, source["treatment_special_perimeter"][0])
        deduped = {**updated, "treatment_special_perimeter": [new.replace(" || zones_number = 3", "", 1), default]}
        self.assertEqual(session._rule_group_binding(updated, "special_perimeter"),
                         session._rule_group_binding(deduped, "special_perimeter"))
        ambiguous = {**updated, "treatment_special_perimeter": [new.replace("zones_number = 3", "zones_number = 9", 1), default]}
        with self.assertRaisesRegex(ValueError, "ambiguous.*zones_number"):
            session._parameters(ambiguous)
        frozen = session._sharp_perimeter_parameters(updated, {"freeze_spacing": True})
        self.assertIn("spacing_option = freeze || number_or_length = none", frozen["treatment_special_perimeter"][0])
        self.assertEqual(frozen["treatment_special_perimeter"][0].count("zones_number = 3"), 2)

    def test_bridge_rejects_unpaired_and_empty_rule_treatment_families(self):
        invalid = (
            {"treatment_hole_2d": ["nodes||32"]},
            {"rule_hole_2d": [], "treatment_hole_2d": ["nodes||32"]},
        )
        for parameters in invalid:
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    self.run_operation(
                        "batchmesh_session_plan",
                        {**self.common, "parameters": parameters},
                    )
        self.assertEqual(self.batchmesh.read_calls, [])
        self.assertEqual(self.batchmesh.set_calls, [])

    def test_repeated_fields_require_paired_non_empty_lists_and_route_exact_names(self):
        submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            submitted.append(tool)
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        server = FastMCP("batchmesh-session")
        session_mcp.register(server, submit)
        common = {
            "operation_id": "batchmesh-session",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "process-session",
                "generation": 1,
            },
            "expected_model": {"epoch": 1},
            "deck": 1,
            "session_id": 3,
        }
        model = server._tool_manager.get_tool("ansa_batchmesh_session").fn_metadata.arg_model
        invalid = (
            {"treatment_hole_2d": "nodes||16"},
            {"treatment_hole_2d": ["nodes||16"]},
            {"rule_hole_2d": [], "treatment_hole_2d": ["nodes||16"]},
        )
        for parameters in invalid:
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValidationError):
                    model.model_validate({
                        **common,
                        "action": "plan",
                        "parameters": parameters,
                    })
        pair = {
            "rule_hole_2d": ["shape=round"],
            "treatment_hole_2d": ["nodes||16"],
        }
        asyncio.run(server.call_tool("ansa_batchmesh_session", {
            **common, "operation_id": "read", "action": "read",
            "fields": ["bm_features_handling"],
        }))
        asyncio.run(server.call_tool("ansa_batchmesh_session", {
            **common, "operation_id": "plan", "action": "plan",
            "parameters": pair,
        }))
        asyncio.run(server.call_tool("ansa_batchmesh_session", {
            **common, "operation_id": "apply", "action": "apply",
            "parameters": pair,
            "expected_plan_sha256": "a" * 64,
            "backup_path": "C:/models/backup.ansa",
        }))
        self.assertEqual(submitted, [
            "batchmesh_session_read",
            "batchmesh_session_plan",
            "batchmesh_session_apply",
        ])
        self.assertFalse(model.model_json_schema()["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
