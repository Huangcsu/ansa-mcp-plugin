"""Single Feature Treatment 的计划、提交和不确定结果边界。"""

import sys
import types
import unittest
from unittest.mock import Mock, patch

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from ansa_mcp_bridge.operations import feature_treatment
from ansa_mcp_plugin.mcp import feature_treatment as mcp_feature_treatment
from ansa_mcp_plugin.mcp.schemas import ToolResult


FILLET_ROWS = (
    "3 || name = none || defeaturing = false || defeaturing_option = split"
    " || forbid_join_perimeters_created_from_split = false"
    " || join_upper_lower_perimeters_during_split = true"
    " || length = false || length_value = none || rows = true || rows_option = specific"
    " || custom_distortion = false || distortion_distance = 20% || distortion_angle = 0."
    " || even_rows = false || rows_number = 4"
)


def _clean(*, applying=False):
    value = {
        "deck": 1,
        "part_id": 10,
        "feature_type": "HOLE 2D",
        "feature_id": 20,
        "treatment_hole_2d": "shape=circle; size=8",
    }
    if applying:
        value.update(expected_plan_sha256="a" * 64, backup_path="C:/tmp/backup.ansa")
    return value


def _prepared(handler=None, feature=None):
    feature = feature or types.SimpleNamespace(_id=20, ansa_type=lambda deck: "HOLE 2D")
    prepared = {
        "context": {"epoch": 1, "session_id": "session"},
        "scope": {"complete": True, "entity_count": 4, "types": {}, "sha256": "b" * 64},
        "feature": {
            "part_id": 10,
            "entity": {"deck": 1, "type": "HOLE 2D", "id": 20},
            "card": {"entity": {"deck": 1, "type": "HOLE 2D", "id": 20},
                     "card_fields": ["Shape"], "fields": {"Shape": "Round"}},
            "members": [
                {"deck": 1, "type": "FACE", "id": 30},
                {"deck": 1, "type": "CONS", "id": 40},
            ],
        },
        "handler": handler or types.SimpleNamespace(),
        "feature_entity": feature,
    }
    request = {key: value for key, value in _clean().items()}
    prepared["plan_sha256"] = feature_treatment._hash({
        "request": request,
        "context": prepared["context"],
        "model_scope_sha256": prepared["scope"]["sha256"],
        "feature": prepared["feature"],
    })
    return prepared


class FeatureTreatmentBridgeTests(unittest.TestCase):
    def setUp(self):
        self.state = types.SimpleNamespace(assert_main=Mock())
        self.base = types.SimpleNamespace()
        self.constants = types.SimpleNamespace(NASTRAN=1)

    def test_foreign_feature_and_stale_scope_are_rejected_before_native_call(self):
        part = types.SimpleNamespace(_id=10)
        part_ref = {"deck": 1, "type": "ANSAPART", "id": 10}
        foreign = types.SimpleNamespace(_id=99, ansa_type=lambda deck: "HOLE 2D")
        handler = types.SimpleNamespace(
            get_features_of_part=Mock(),
            set_custom_treatment=Mock(),
        )
        self.base.FeatureHandler = lambda parts: handler
        with patch.object(feature_treatment.catalog, "_get_entity",
                          return_value=(part, part_ref)), patch.object(
                feature_treatment.volume, "_execution_context",
                return_value={"epoch": 1}), patch.object(
                feature_treatment.reads, "_inventory",
                return_value=([{"query_status": "ok", "errors": {}}],
                              [(10, {"deck": 1, "type": "HOLE 2D", "id": 99}, foreign)])):
            with self.assertRaisesRegex(ValueError, "identity"):
                feature_treatment._capture(self.state, self.base, 1, _clean())
        handler.set_custom_treatment.assert_not_called()

        cleaned = _clean(applying=True)
        cleaned["expected_plan_sha256"] = "f" * 64
        with patch.object(feature_treatment, "_normalize", return_value=cleaned), patch.object(
                feature_treatment.catalog, "_deck", return_value=1), patch.object(
                feature_treatment.native, "_check_nastran"), patch.object(
                feature_treatment, "_capture", return_value=_prepared(handler)), patch.object(
                feature_treatment.native, "_backup_preflight") as backup:
            with self.assertRaisesRegex(ValueError, "stale"):
                feature_treatment.apply(self.state, self.base, self.constants, cleaned)
        backup.assert_not_called()
        handler.set_custom_treatment.assert_not_called()

    def test_apply_uses_exact_payload_and_false_then_reports_unverified(self):
        handler = types.SimpleNamespace(set_custom_treatment=Mock(return_value=None))
        prepared = _prepared(handler)
        cleaned = _clean(applying=True)
        cleaned["expected_plan_sha256"] = prepared["plan_sha256"]
        with patch.object(feature_treatment, "_normalize", return_value=cleaned), patch.object(
                feature_treatment.catalog, "_deck", return_value=1), patch.object(
                feature_treatment.native, "_check_nastran"), patch.object(
                feature_treatment, "_capture", return_value=prepared), patch.object(
                feature_treatment.native, "_backup_preflight",
                return_value=("backup", "current", {})), patch.object(
                feature_treatment.native, "_verify_backup", return_value={"verified": True}), patch.object(
                feature_treatment.volume, "_same_context") as same_context:
            result = feature_treatment.apply(
                self.state, self.base, self.constants, cleaned
            )

        handler.set_custom_treatment.assert_called_once_with(
            prepared["feature_entity"],
            {"treatment_hole_2d": "shape=circle; size=8"},
            apply_treatment=False,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "submitted_unverified")
        self.assertEqual(result["binding_readback"], "unknown")
        self.assertFalse(result["treatment_parameters_verified"])
        self.assertFalse(result["mesh_generated"])
        self.assertTrue(result["cad_scope_verified"])
        self.assertTrue(result["fe_scope_verified"])
        self.assertIsNone(result["native_return"])
        self.assertEqual(same_context.call_count, 2)

    def test_clear_uses_a_null_native_setting_and_preserves_unverified_status(self):
        handler = types.SimpleNamespace(set_custom_treatment=Mock(return_value=None))
        prepared = _prepared(handler)
        params = {
            "deck": 1, "part_id": 10, "feature_type": "HOLE 2D", "feature_id": 20,
            "clear_treatment": True, "expected_plan_sha256": prepared["plan_sha256"],
            "backup_path": "C:/tmp/backup.ansa",
        }
        with (
            patch.object(feature_treatment.catalog, "_deck", return_value=1),
            patch.object(feature_treatment, "_capture", return_value=prepared),
            patch.object(feature_treatment.native, "_backup_preflight", return_value=("backup", "current", {})),
            patch.object(feature_treatment.native, "_verify_backup", return_value={"verified": True}),
            patch.object(feature_treatment.volume, "_same_context"),
        ):
            result = feature_treatment.apply(self.state, self.base, self.constants, params)
        handler.set_custom_treatment.assert_called_once_with(
            prepared["feature_entity"], {"treatment_hole_2d": None}, apply_treatment=False,
        )
        self.assertEqual(result["status"], "submitted_unverified")
        self.assertTrue(result["cad_scope_verified"])
        self.assertFalse(result["treatment_parameters_verified"])

    def test_native_exception_marks_possible_effects_without_retry_or_restore(self):
        setter = Mock(side_effect=RuntimeError("lost native reply"))
        handler = types.SimpleNamespace(set_custom_treatment=setter)
        prepared = _prepared(handler)
        capture = Mock(return_value=prepared)
        cleaned = _clean(applying=True)
        cleaned["expected_plan_sha256"] = prepared["plan_sha256"]
        with patch.object(feature_treatment, "_normalize", return_value=cleaned), patch.object(
                feature_treatment.catalog, "_deck", return_value=1), patch.object(
                feature_treatment.native, "_check_nastran"), patch.object(
                feature_treatment, "_capture", capture), patch.object(
                feature_treatment.native, "_backup_preflight",
                return_value=("backup", "current", {})), patch.object(
                feature_treatment.native, "_verify_backup", return_value={"verified": True}), patch.object(
                feature_treatment.volume, "_same_context"):
            result = feature_treatment.apply(
                self.state, self.base, self.constants, cleaned
            )

        setter.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unknown")
        self.assertTrue(result["possible_effects"])
        self.assertTrue(result["recovery_required"])
        self.assertFalse(result["treatment_parameters_verified"])
        self.assertTrue(result["post_scope_readback_attempted"])
        self.assertTrue(result["cad_scope_verified"])
        self.assertTrue(result["fe_scope_verified"])
        self.assertEqual(result["model_scope_after"], prepared["scope"])
        self.assertEqual(result["feature_after"], prepared["feature"])
        self.assertEqual(capture.call_count, 3)

    def test_unexpected_native_return_fails_even_when_scope_is_unchanged(self):
        setter = Mock(return_value=1)
        handler = types.SimpleNamespace(set_custom_treatment=setter)
        prepared = _prepared(handler)
        cleaned = _clean(applying=True)
        cleaned["expected_plan_sha256"] = prepared["plan_sha256"]
        with patch.object(feature_treatment, "_normalize", return_value=cleaned), patch.object(
                feature_treatment.catalog, "_deck", return_value=1), patch.object(
                feature_treatment.native, "_check_nastran"), patch.object(
                feature_treatment, "_capture", return_value=prepared), patch.object(
                feature_treatment.native, "_backup_preflight",
                return_value=("backup", "current", {})), patch.object(
                feature_treatment.native, "_verify_backup", return_value={"verified": True}), patch.object(
                feature_treatment.volume, "_same_context"):
            result = feature_treatment.apply(
                self.state, self.base, self.constants, cleaned
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["native_return"], 1)
        self.assertTrue(result["possible_effects"])
        self.assertTrue(result["recovery_required"])
        self.assertTrue(result["cad_scope_verified"])
        self.assertTrue(result["fe_scope_verified"])

    def test_fillet_rows_reject_unsupported_values_before_inspecting_the_model(self):
        request = {"deck": 1, "part_id": 10, "feature_type": "FILLET", "feature_id": 20}
        with patch.object(feature_treatment, "_capture") as capture:
            for field, before, after in (
                ("defeaturing", "false", "true"),
                ("distortion_angle", "0.", "invalid"),
            ):
                using = FILLET_ROWS.replace(f"{field} = {before}", f"{field} = {after}")
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                    feature_treatment.plan(
                        self.state, self.base, self.constants, {**request, "treatment_fillet": using}
                    )
        capture.assert_not_called()

    def test_fillet_with_existing_macro_shells_rejects_before_backup(self):
        part = object()
        feature = types.SimpleNamespace(ansa_type=lambda _deck: "FILLET")
        part_ref = {"deck": 1, "type": "ANSAPART", "id": 10}
        feature_ref = {"deck": 1, "type": "FILLET", "id": 20}
        face_ref = {"deck": 1, "type": "FACE", "id": 30}
        handler = types.SimpleNamespace(get_features_of_part=Mock(), set_custom_treatment=Mock())
        self.base.FeatureHandler = lambda _parts: handler
        request = {"deck": 1, "part_id": 10, "feature_type": "FILLET", "feature_id": 20,
                   "treatment_fillet": FILLET_ROWS, "backup_path": "C:/tmp/backup.ansa",
                   "expected_plan_sha256": "a" * 64}
        with (
            patch.object(feature_treatment.catalog, "_deck", return_value=1),
            patch.object(feature_treatment.native, "_check_nastran"),
            patch.object(feature_treatment.catalog, "_get_entity", return_value=(part, part_ref)),
            patch.object(feature_treatment.catalog, "_entity_reference", return_value=feature_ref),
            patch.object(feature_treatment.volume, "_execution_context", return_value={"epoch": 1}),
            patch.object(feature_treatment.volume, "_read_full_card", return_value={"fields": {}}),
            patch.object(feature_treatment.volume, "_collect", return_value=[(object(), face_ref)]),
            patch.object(feature_treatment.reads, "_inventory",
                         return_value=([{"query_status": "ok"}], [(10, feature_ref, feature)])),
            patch.object(feature_treatment.reads, "_attached_shells",
                         return_value={"macro_sources": [{"shell_ids": [40]}]}),
            patch.object(feature_treatment.native, "_backup_preflight") as backup,
        ):
            with self.assertRaisesRegex(ValueError, "unmeshed"):
                feature_treatment.apply(self.state, self.base, self.constants, request)
        backup.assert_not_called()
        handler.set_custom_treatment.assert_not_called()


class FeatureTreatmentMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_schema_defaults_to_plan_and_apply_submits_exact_tool(self):
        submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            submitted.append((tool, params, operation_id, expected_target, expected_model, ttl))
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        server = FastMCP("feature-treatment-schema")
        mcp_feature_treatment.register(server, submit)
        schema = server._tool_manager.get_tool("ansa_feature_treatment").parameters
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["properties"]["action"]["default"], "plan")
        base = {
            "operation_id": "treatment-1",
            "expected_target": {
                "backend_id": "backend",
                "instance_id": "instance",
                "session_id": "session",
                "generation": 1,
            },
            "expected_model": {"epoch": 1},
            "deck": 1,
            "part_id": 10,
            "feature_type": "HOLE 2D",
            "feature_id": 20,
            "treatment_hole_2d": "shape=circle; size=8",
        }
        await server.call_tool("ansa_feature_treatment", base)
        await server.call_tool(
            "ansa_feature_treatment",
            {
                **base,
                "operation_id": "treatment-2",
                "action": "apply",
                "expected_plan_sha256": "a" * 64,
                "backup_path": "C:/tmp/backup.ansa",
                "ttl_seconds": 45,
            },
        )
        self.assertEqual(submitted[0][0], "feature_treatment_plan")
        self.assertEqual(submitted[1][0], "feature_treatment_apply")
        self.assertEqual(submitted[1][1]["expected_plan_sha256"], "a" * 64)
        with self.assertRaises(ToolError):
            await server.call_tool(
                "ansa_feature_treatment",
                {**base, "treatment_hole_2d": "first\nsecond"},
            )
        fillet = {
            **base, "operation_id": "treatment-fillet", "feature_type": "FILLET",
            "treatment_fillet": FILLET_ROWS,
        }
        rejected = await server.call_tool("ansa_feature_treatment", fillet)
        self.assertTrue(rejected.isError)
        self.assertEqual(len(submitted), 2)
        del fillet["treatment_hole_2d"]
        await server.call_tool("ansa_feature_treatment", fillet)
        self.assertEqual(submitted[-1][0], "feature_treatment_plan")
        self.assertEqual(submitted[-1][1]["treatment_fillet"], FILLET_ROWS)
        self.assertNotIn("treatment_hole_2d", submitted[-1][1])

        clear = {**base, "operation_id": "treatment-clear", "clear_treatment": True}
        count = len(submitted)
        self.assertTrue((await server.call_tool("ansa_feature_treatment", clear)).isError)
        del clear["treatment_hole_2d"]
        self.assertTrue((await server.call_tool(
            "ansa_feature_treatment", {**clear, "feature_type": "FILLET"},
        )).isError)
        self.assertEqual(len(submitted), count)
        await server.call_tool("ansa_feature_treatment", clear)
        self.assertEqual(submitted[-1][0], "feature_treatment_plan")
        self.assertIs(submitted[-1][1]["clear_treatment"], True)
        self.assertNotIn("treatment_hole_2d", submitted[-1][1])


if __name__ == "__main__":
    unittest.main()
