"""只读关联、数据状态和同模型编辑后的证据失效。"""

import copy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ansa_mcp_bridge.operations import (
    model_feature_associations as associations,
)
from ansa_mcp_bridge.operations import structured_evidence, structured_meshing
from tests.unit import test_model_features as legacy


class AssociationChecks(unittest.TestCase):
    run_tool = legacy.ModelFeaturesChecks.run_tool

    def setUp(self):
        legacy.ModelFeaturesChecks.setUp(self)
        self.state.authorization = {
            "backend_id": "backend",
            "generation": 1,
        }
        self.state.identity = lambda: {
            "instance_id": self.state.instance_id,
            "session_id": self.state.session_id,
        }
        self.base.GetLengthUnits = lambda: "millimeter"
        self.face = self.base.add("FACE", 10, PID=1, X=0.0)
        self.cons = self.base.add("CONS", 20, Length=3.0)
        self.members = {
            "FILLET": [self.face, self.cons],
            "CHAMFER": [self.face],
        }
        original_collect = self.base.CollectEntities

        def collect(deck, container, kind, *args, **kwargs):
            if container in (self.fillet, self.chamfer):
                value = self.members[container._type]
                if isinstance(value, Exception):
                    raise value
                return value
            return original_collect(deck, container, kind, *args, **kwargs)

        self.base.CollectEntities = collect
        self.base.GetFacesOfCons = lambda cons: [self.face]

        def witness(state, base, deck, scope, stats, **kwargs):
            # CAD witness has its own native/unit tests; vary geometric input here.
            digest = associations.geometry._hash({
                "faces": scope,
                "geometry": self.face.fields,
            })
            return {
                "parts": [{"id": 10, "type": "FACE", "part_id": 1}],
                "vertices": [],
                "boundaries": [{"id": 20}],
                "source_snapshot_sha256": digest,
                "cad_export_sha256": digest,
            }, {}

        patcher = patch.object(
            associations.geometry,
            "_witness",
            side_effect=witness,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def details(self, **params):
        return self.run_tool(include_contents=True, **params)

    def page(self, report):
        return structured_meshing.execute(
            self.state,
            "mesh_evidence_page",
            {
                "deck": 1,
                "report_id": report["report_id"],
                "section": "features",
                "offset": 0,
                "limit": 10,
            },
        )

    def test_read_only_contents_and_digest_are_stable_across_fields_and_pages(self):
        before = copy.deepcopy({
            key: value.fields
            for key, value in self.base.entities.items()
        })
        result = self.details(limit=1)
        self.assertEqual(result["evidence_status"], "ok")
        self.assertEqual(result["features"][0]["face_ids"], [10])
        second = self.details(
            offset=1,
            fields=[],
            expected_snapshot_sha256=result["snapshot_sha256"],
        )
        self.assertEqual(second["snapshot_sha256"], result["snapshot_sha256"])
        self.assertTrue(second["snapshot_matches_expected"])
        self.assertEqual(second["features"][0]["cons_ids"], [20])
        self.assertEqual(
            second["source"]["recognition_validity"].split(";")[0],
            "unknown",
        )
        self.assertTrue(self.page(result)["complete"])
        self.assertEqual(
            before,
            {
                key: value.fields
                for key, value in self.base.entities.items()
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

    def test_contents_changes_stale_old_evidence_without_epoch_change(self):
        result = self.details()
        self.face.fields["X"] = 1.0
        stale = self.details(
            expected_snapshot_sha256=result["snapshot_sha256"]
        )
        self.assertEqual(
            (stale["evidence_status"], stale["validity"]),
            ("stale", "stale"),
        )
        self.assertFalse(stale["complete"])
        self.assertEqual(self.state.model_epoch, 1)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.page(result)
        fresh = self.details()
        self.members["FILLET"] = [self.face]
        with self.assertRaisesRegex(ValueError, "stale"):
            self.page(fresh)
        renewed = self.details()
        self.by_part[1] = []
        with self.assertRaisesRegex(ValueError, "stale"):
            self.page(renewed)

    def test_empty_unreadable_unsupported_and_partial_are_distinct(self):
        self.members["FILLET"] = RuntimeError(
            "native contents unavailable"
        )
        unreadable = self.details(feature_types=["FILLET"])
        self.assertEqual(unreadable["evidence_status"], "unreadable")
        self.assertIsNone(unreadable["features"][0]["contents"])
        unsupported = self.base.add("STAMP", 8, Name="stamp")
        self.by_part[1] = [unsupported]
        self.assertEqual(self.details()["evidence_status"], "unsupported")
        self.by_part[1] = []
        self.assertEqual(self.details()["evidence_status"], "empty")
        self.by_part[1] = [self.chamfer]
        partial = self.details(fields=["Missing"])
        self.assertEqual(partial["evidence_status"], "partial")
        self.assertFalse(partial["complete"])
        self.assertEqual(
            partial["features"][0]["unavailable_fields"],
            ["Missing"],
        )

    def test_paged_details_require_native_validator_and_preserve_complete_snapshot(self):
        with patch(
            "ansa_mcp_bridge.operations.model_features._INLINE_BYTES",
            1,
        ):
            result = self.details()
        self.assertIn("snapshot_sha256", result)
        self.assertEqual(result["kind"], "model_feature_associations")
        with self.assertRaisesRegex(ValueError, "freshness"):
            structured_evidence.read_page(
                self.state,
                1,
                result["report_id"],
                "features",
            )
        self.assertEqual(len(self.page(result)["rows"]), 2)
        with patch.object(associations, "_MAX_MEMBERS", 1):
            with self.assertRaisesRegex(OverflowError, "member"):
                self.details()

    def test_uncovered_hot_point_cannot_claim_current_geometry(self):
        point = self.base.add("HOT POINT", 99)
        self.members["FILLET"].append(point)
        result = self.details(feature_types=["FILLET"])
        self.assertEqual(result["evidence_status"], "partial")
        self.assertEqual(result["validity"], "unknown")
        self.assertFalse(result["complete"])
        self.assertIn(
            "covered",
            result["features"][0]["association_errors"]["geometry"],
        )

    def test_attached_shell_membership_preserves_cad_and_stales_old_pages(self):
        shell = self.base.add("SHELL", 101, PID=1)
        self.base.GetFaceMacro = lambda face: self.face
        self.base.GetFacesOfMacros = lambda macros: [self.face]
        self.base.GetEntityPart = lambda entity: self.part
        mesh = SimpleNamespace(GetMacroShells=lambda macros: [shell])
        with patch.object(
            sys.modules["ansa"],
            "mesh",
            mesh,
            create=True,
        ):
            old = self.details(feature_types=["FILLET"])
            self.members["FILLET"].append(shell)
            current = self.details(feature_types=["FILLET"])
            row = current["features"][0]
            self.assertEqual(
                (row["evidence_status"], row["validity"]),
                ("ok", "current"),
            )
            self.assertEqual(row["face_ids"], [10])
            self.assertEqual(
                [ref["type"] for ref in row["cad_contents"]],
                ["CONS", "FACE"],
            )
            self.assertEqual(row["attached_fe"]["members"][0]["id"], 101)
            with self.assertRaisesRegex(ValueError, "stale"):
                self.page(old)
            mesh.GetMacroShells = lambda macros: []
            rejected = self.details(feature_types=["FILLET"])
            self.assertEqual(rejected["validity"], "unknown")
            self.assertIn(
                "outside",
                rejected["features"][0]["association_errors"]["contents"],
            )
            with self.assertRaisesRegex(ValueError, "stale"):
                self.page(current)
        self.assertEqual(
            (
                self.base.create_calls,
                self.base.set_calls,
                self.base.delete_calls,
            ),
            (0, 0, 0),
        )


if __name__ == "__main__":
    unittest.main()
