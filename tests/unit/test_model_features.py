"""原生 Features 只读边界、缺失证据及分页回归。"""

import copy
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from ansa_mcp_bridge.operations import model_features, structured_evidence
from tests.unit.test_entity_catalog import FakeBase, FakeState


class ModelFeaturesChecks(unittest.TestCase):
    def setUp(self):
        self.base = FakeBase()
        self.state = FakeState()
        self.state.model_epoch = 1
        self.state.instance_id = "features-instance"
        self.state.session_id = "features-session"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state.session_dir = Path(directory.name)
        self.part = self.base.add("ANSAPART", 1, Name="plate", **{
            "Module Id": "plate-1",
            "Features Status": "Recognized",
        })
        self.fillet = self.base.add(
            "FILLET",
            1,
            Name="round",
            **{"Min. Radius": 1.5},
        )
        self.chamfer = self.base.add(
            "CHAMFER",
            1,
            Name="bevel",
            **{"Angle 1": 45.0},
        )
        self.by_part = {1: [self.fillet, self.chamfer]}
        self.constructed = []

        def construct(parts):
            self.constructed.append([part._id for part in parts])

            def get_features(part):
                value = self.by_part[part._id]
                if isinstance(value, Exception):
                    raise value
                return value

            return types.SimpleNamespace(get_features_of_part=get_features)

        self.base.FeatureHandler = construct
        ansa = types.ModuleType("ansa")
        ansa.base = self.base
        ansa.constants = types.SimpleNamespace(NASTRAN=1)
        module_patch = patch.dict(sys.modules, {"ansa": ansa})
        module_patch.start()
        self.addCleanup(module_patch.stop)

    def run_tool(self, tool="model_features_list", **params):
        return model_features.execute(
            self.state,
            tool,
            {"deck": 1, "part_ids": [1], **params},
        )

    def test_status_distinguishes_unrecognized_empty_and_failed_without_writes(self):
        for part_id, status, collection in (
            (2, "Not Recognized", []),
            (3, "Recognized", []),
            (4, "Recognized", RuntimeError("native read unavailable")),
        ):
            self.base.add(
                "ANSAPART",
                part_id,
                Name=str(part_id),
                **{"Features Status": status},
            )
            self.by_part[part_id] = collection
        before = copy.deepcopy({
            key: entity.fields
            for key, entity in self.base.entities.items()
        })
        result = self.run_tool(
            "model_features_status",
            part_ids=[4, 3, 2, 1],
        )
        one, two, three, four = result["parts"]
        self.assertEqual(
            one["counts_by_type"],
            {"CHAMFER": 1, "FILLET": 1},
        )
        self.assertEqual(
            (two["features_status"], two["feature_count"]),
            ("Not Recognized", 0),
        )
        self.assertEqual(
            (three["features_status"], three["feature_count"]),
            ("Recognized", 0),
        )
        self.assertEqual(four["query_status"], "failed")
        self.assertIsNone(four["feature_count"])
        self.assertIn("features", four["errors"])
        self.assertFalse(result["collection_complete"])
        self.assertEqual(
            before,
            {
                key: entity.fields
                for key, entity in self.base.entities.items()
            },
        )
        self.assertEqual(
            (
                self.base.create_calls,
                self.base.set_calls,
                self.base.delete_calls,
            ),
            (0, 0, 0),
        )
        self.assertEqual(self.state.assertions, 1)

    def test_list_uses_type_and_id_and_part_ownership_with_live_pages(self):
        first = self.run_tool(limit=1)
        self.assertEqual(first["total"], 2)
        self.assertEqual(
            first["features"][0]["entity"],
            {"deck": 1, "type": "CHAMFER", "id": 1},
        )
        self.assertEqual(first["features"][0]["part_id"], 1)
        self.assertEqual(first["next_offset"], 1)
        second = self.run_tool(offset=1, limit=1)
        self.assertEqual(second["features"][0]["entity"]["type"], "FILLET")
        self.assertIsNone(second["next_offset"])
        filtered = self.run_tool(
            feature_types=["FILLET"],
            fields=["Min. Radius", "Treatment"],
        )
        row = filtered["features"][0]
        self.assertEqual(row["fields"], {"Min. Radius": 1.5})
        self.assertEqual(row["unavailable_fields"], ["Treatment"])
        self.assertFalse(filtered["complete"])
        identifiers = self.run_tool(fields=[])
        self.assertEqual(identifiers["features"][0]["fields"], {})
        self.assertIn(
            "Angle 1",
            identifiers["features"][0]["card_fields"],
        )
        self.assertEqual(
            json.loads(json.dumps(first, allow_nan=False)),
            first,
        )

    def test_scope_validation_precedes_handler_and_deck_never_changes(self):
        for params in (
            {"part_ids": [True]},
            {"part_ids": [1, 1]},
            {"part_ids": [99]},
            {"deck": 2},
        ):
            with self.subTest(params=params):
                with self.assertRaises((ValueError, LookupError)):
                    self.run_tool(**params)
        self.assertEqual(self.constructed, [])
        self.assertEqual(self.base.deck, 1)

    def test_bad_card_values_are_explicit_and_partial_collection_has_no_total(self):
        self.fillet.fields["Min. Radius"] = float("nan")
        result = self.run_tool(feature_types=["FILLET"])
        self.assertFalse(result["complete"])
        self.assertNotIn("Min. Radius", result["features"][0]["fields"])
        self.assertIn("Min. Radius", result["features"][0]["errors"])
        self.assertEqual(result["features"][0]["fields"]["Name"], "round")
        self.by_part[1] = None
        failed = self.run_tool()
        self.assertIsNone(failed["total"])
        self.assertFalse(failed["collection_complete"])
        self.assertEqual(failed["observed_total"], 0)

    def test_large_read_uses_existing_evidence_and_rejects_new_model_context(self):
        with patch.object(model_features, "_INLINE_BYTES", 1):
            descriptor = self.run_tool()
        self.assertTrue(descriptor["stored_complete"])
        self.assertFalse(descriptor["usable_for_mutation"])
        page = structured_evidence.read_page(
            self.state,
            1,
            descriptor["report_id"],
            "features",
            limit=1,
        )
        self.assertEqual(page["rows"][0]["entity"]["type"], "CHAMFER")
        self.state.model_epoch += 1
        with self.assertRaisesRegex(ValueError, "different model context"):
            structured_evidence.read_page(
                self.state,
                1,
                descriptor["report_id"],
                "features",
            )

    def test_card_and_inventory_budgets_do_not_silently_truncate(self):
        self.fillet.fields["Comment"] = "x" * 40000
        result = self.run_tool(
            feature_types=["FILLET"],
            fields=["Comment"],
        )
        self.assertFalse(result["complete"])
        self.assertIn(
            "budget",
            result["features"][0]["errors"]["Comment"],
        )
        with patch.object(model_features, "_MAX_FEATURES", 1):
            with self.assertRaisesRegex(OverflowError, "associations"):
                self.run_tool()
        self.base.add(
            "ANSAPART",
            2,
            **{"Features Status": "Recognized"},
        )
        self.by_part[1] = [self.fillet, self.fillet]
        self.by_part[2] = [self.chamfer, self.fillet]
        with patch.object(model_features, "_MAX_FEATURES", 3):
            with self.assertRaisesRegex(OverflowError, "associations"):
                self.run_tool(part_ids=[1, 2])


if __name__ == "__main__":
    unittest.main()
