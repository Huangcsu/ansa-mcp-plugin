"""Replacement, engineering reference and failure-path regression tests."""

import copy
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import surface_remesh as remesh
from ansa_mcp_bridge.operations import surface_remesh_by_length
from tests.unit.test_cons_seed import Entity, _audit_case, _row
from tests.unit.test_perimeter_edit import prepared as seed_prepared


DECK = SimpleNamespace(NASTRAN=1, ABAQUS=4, LSDYNA=2, ANSYS=6, OPTISTRUCT=23, NXNASTRAN=25)


def request():
    return {"deck": 1, "faces": [{"id": 5, "expected_fields": {"Frozen": "NO", "PID": 3},
            "expected_macro_id": 5, "expected_shell_ids": [10]}], "remesh": {
            "algorithm": "FREE", "element_type": "quad", "element_order": "1st Order",
            "boundary_policy": "preserve", "target_length": 1.,
            "expected_scope_sha256": "a"*64, "expected_seed_snapshot_sha256": "b"*64,
            "backup_path": "new.ansa"}}


def length_request():
    return {
        "method": "remesh_by_length",
        "deck": 1,
        "faces": [{
            "id": 5,
            "expected_fields": {"Frozen": "NO", "PID": 3},
            "expected_macro_id": 5,
            "expected_shell_ids": [10],
        }],
        "target_length": 2.5,
        "element_type": "mixed",
        "backup_path": r"F:\backups\before-remesh.ansa",
    }


def shell():
    fields = {"type": "CQUAD4", "EID": 10, "PID": 3,
              **{f"G{i}": i for i in range(1, 5)},
              "mat.orient": "MCID", "MCID": None, "ZOFFS": None, "TFLAG": " ",
              **{f"T{i}": 0. for i in range(1, 5)}, "FROZEN": "NO", "FROZEN_ID": "NO",
              "FROZEN_DELETE": "NO", "FREEZE ON DEPENETRATION": "NO", "Comment": ""}
    return {"card_fields": list(fields), "fields": fields}


def deck_shell(deck):
    cards = remesh.mesh_cards(deck, DECK)
    if not cards.named_element_shapes:
        return shell()
    fields = {
        "type": "QUAD4" if deck == DECK.ANSYS else "QUAD", cards.shell_id_field: 10, "PID": 3,
        "mat.orient": "mcid" if deck == DECK.ABAQUS else "MCID",
        "FROZEN": "NO", "FROZEN_DELETE": "NO", "FROZEN_ID": "NO",
        "FREEZE ON DEPENETRATION": "NO",
        **{
            f"{cards.connectivity_prefix}{index}": index
            for index in range(1, 5)
        },
    }
    if deck == DECK.ABAQUS:
        fields.update({"mcid": None, "Shell Stiffness": "NO"})
    return {"entity": {"type": cards.shell_type, "id": 10},
            "card_fields": list(fields), "fields": fields}


def deck_node(deck, ident=1):
    cards = remesh.mesh_cards(deck, DECK)
    if not cards.named_element_shapes:
        fields = {
            "TYPE": "GRID", "NID": ident, "CP": 0, "CD": 0, "PS": 0, "SEID": 0,
            "X1": float(ident), "X2": 0.0, "X3": 0.0,
            "FROZEN_ID": "NO", "FROZEN_DELETE": "NO", "DEFINED": "YES",
            "AUXILIARY": "NO",
        }
        kind = "GRID"
    else:
        fields = {
            cards.node_id_field: ident,
            "DEFINED": "YES", "AUXILIARY": "NO", "FROZEN_ID": "NO", "FROZEN_DELETE": "NO",
            **dict(zip(cards.basic_coordinate_fields, ("" for _ in cards.basic_coordinate_fields))),
            **dict(zip(cards.xyz_fields, (float(ident), 0.0, 0.0))),
        }
        if cards.shell_type == "SHELL":
            fields["NSET"] = ""
        else:
            fields.update(TC="0: none", RC="0: none")
        kind = cards.node_type
    return {"entity": {"type": kind, "id": ident},
            "card_fields": list(fields), "fields": fields}


def audit_case(reuse=False):
    prepared, before, _ = _audit_case()
    point = seed_prepared()["before"]["grids"][-1]
    before["grids"].append(point)
    before["entities"].extend([_row("SHELL", 10, fields={"EID": 10}),
                               _row("GRID", 9, fields=point["card"]["fields"])])
    after = copy.deepcopy(before)
    after["entities"] = [r for r in after["entities"] if (r["entity"]["type"], r["entity"]["id"]) not in {("SHELL", 10), ("GRID", 9)}]
    after["grids"] = [r for r in after["grids"] if r["id"] != 9]
    shell_id, node_id = (10, 9) if reuse else (20, 11)
    point = copy.deepcopy(point)
    point["id"] = point["card"]["fields"]["NID"] = node_id
    after["grids"].append(point)
    after["entities"].extend([_row("SHELL", shell_id, fields={"EID": shell_id}),
                              _row("GRID", node_id, fields=point["card"]["fields"])])
    prepared.update(old_shell_ids=[10], old_interior_ids=[9], source_faces=[{"id": 5, "part_id": 3}])
    return prepared, after, {"shell_ids": [shell_id], "node_ids": [1, 2, node_id]}


class SurfaceRemeshTests(unittest.TestCase):
    def test_length_remesh_normalizes_only_its_explicit_contract(self):
        clean = surface_remesh_by_length._params(length_request())
        self.assertEqual(clean["deck"], 1)
        self.assertEqual(clean["face_ids"], [5])
        self.assertEqual(clean["target_length"], 2.5)

        invalid = (
            {"method": "mesh"},
            {"deck": True},
            {"target_length": True},
            {"target_length": float("inf")},
            {"element_type": "bar"},
            {"unexpected": 1},
        )
        for change in invalid:
            with self.subTest(change=change), self.assertRaises((TypeError, ValueError)):
                surface_remesh_by_length._params({**length_request(), **change})

    def test_length_remesh_invalid_request_has_no_possible_effects(self):
        state = SimpleNamespace(assert_main=Mock())
        result = surface_remesh_by_length.apply(
            state, None, None, None, None, {**length_request(), "method": "length"}
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["api_called"])
        self.assertFalse(result["backup_attempted"])
        self.assertFalse(result["possible_effects"])
        self.assertFalse(result["recovery_required"])
        self.assertIn("remesh_by_length", result["error"])

    def test_length_remesh_rejects_feature_member_missing_from_card_references(self):
        feature = {"deck": 1, "type": "HOLE 2D", "id": 2}
        shell_member = {"deck": 1, "type": "SHELL", "id": 10}
        mesh = {"faces": [], "node_ids": [], "shell_ids": [10]}
        with (patch.object(surface_remesh_by_length.model_features, "_inventory",
                           return_value=([], [(1, feature, object())])),
              patch.object(surface_remesh_by_length.guards, "_collect",
                           return_value=[(object(), shell_member)]),
              patch.object(surface_remesh_by_length.guards, "_read_full_card") as read_card):
            with self.assertRaisesRegex(ValueError, "Feature references replaceable SHELL or GRID"):
                surface_remesh_by_length._feature_witness(
                    Mock(), 1, {}, mesh, set(), DECK
                )
        read_card.assert_not_called()

    def setUp(self):
        self.state = SimpleNamespace(assert_main=Mock())
        self.base = SimpleNamespace(
            GetEntity=lambda d, k, i: Entity(k, i),
            TypesInCategory=lambda d, k: [],
            CollectEntities=lambda *a, **kw: [],
            GetEntityCardValues=lambda d, e, f: {"__id__": e._id, "__type__": e.kind})
        self.mesh = SimpleNamespace(RemeshShells=Mock(return_value=[Entity("SHELL", 20)]),
                                    Create4SidedMesh=Mock(return_value=SimpleNamespace(meshed_ents=[Entity("FACE", 5)])))

    def test_strict_normalization_rejects_unbounded_or_ambiguous_modes(self):
        self.assertEqual(remesh.normalize(request())["face_ids"], [5])
        for field, value in (("algorithm", "CFD"), ("element_type", ""),
                             ("target_length", True), ("target_length", float("inf")),
                             ("element_order", "2nd Order"), ("boundary_policy", "change"),
                             ("expected_scope_sha256", "A"*64)):
            args = request(); args["remesh"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises((ValueError, TypeError)):
                remesh.normalize(args)
        for change in ({"deck": True}, {"target_length": 2.}, {"seed_scope": {}}):
            with self.assertRaises((ValueError, TypeError)):
                remesh.normalize({**request(), **change})
        args = request(); args["remesh"].update(algorithm="mapped", element_type="mixed")
        with self.assertRaisesRegex(ValueError, "quad"):
            remesh.normalize(args)

    def test_shell_engineering_and_metadata_are_not_discarded(self):
        remesh._shell_definition(shell(), DECK.NASTRAN, DECK)
        for field, value in (("MCID", 7), ("ZOFFS", .1), ("T1", .5), ("FROZEN", "YES"),
                             ("FROZEN_DELETE", "YES"), ("Comment", "keep"), ("FUTURE", [1])):
            row = shell(); row["fields"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                remesh._shell_definition(row, DECK.NASTRAN, DECK)
        row = shell(); row["card_fields"].remove("ZOFFS")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            remesh._shell_definition(row, DECK.NASTRAN, DECK)

    def test_shell_and_node_cards_use_each_deck_layout(self):
        for deck in (DECK.NASTRAN, DECK.ABAQUS, DECK.LSDYNA, DECK.ANSYS):
            with self.subTest(deck=deck):
                remesh._shell_definition(deck_shell(deck), deck, DECK)
                remesh._shell_node_definition(deck_node(deck), deck, DECK)

        abaqus_shell = deck_shell(DECK.ABAQUS)
        abaqus_shell["fields"]["NSET"] = "BOUNDARY"
        with self.assertRaisesRegex(ValueError, "NSET"):
            remesh._shell_definition(abaqus_shell, DECK.ABAQUS, DECK)
        lsdyna_shell = deck_shell(DECK.LSDYNA)
        lsdyna_shell["fields"]["SECTION"] = "THICK"
        with self.assertRaisesRegex(ValueError, "SECTION"):
            remesh._shell_definition(lsdyna_shell, DECK.LSDYNA, DECK)

        abaqus_node = deck_node(DECK.ABAQUS)
        abaqus_node["fields"]["NSET"] = "BOUNDARY"
        with self.assertRaisesRegex(ValueError, "NSET"):
            remesh._shell_node_definition(abaqus_node, DECK.ABAQUS, DECK)
        nastran_node = deck_node(DECK.NASTRAN)
        nastran_node["fields"]["CD"] = 3
        with self.assertRaisesRegex(ValueError, "CD"):
            remesh._shell_node_definition(nastran_node, DECK.NASTRAN, DECK)
        lsdyna_node = deck_node(DECK.LSDYNA)
        lsdyna_node["fields"]["TC"] = "1: constraint"
        with self.assertRaisesRegex(ValueError, "TC"):
            remesh._shell_node_definition(lsdyna_node, DECK.LSDYNA, DECK)
        ansys_node = deck_node(DECK.ANSYS)
        ansys_node["fields"]["NODAL COORD"] = 7
        with self.assertRaisesRegex(ValueError, "NODAL COORD"):
            remesh._shell_node_definition(ansys_node, DECK.ANSYS, DECK)

    def test_membership_and_replaceable_keys_follow_native_deck_types(self):
        expected = {
            DECK.NASTRAN: {"SHELL", "GRID"},
            DECK.ABAQUS: {"SHELL", "NODE"},
            DECK.LSDYNA: {"ELEMENT_SHELL", "NODE"},
        }
        data = {"shell_ids": [10], "node_ids": [1, 2, 3, 4]}
        for deck, kinds in expected.items():
            with self.subTest(deck=deck):
                keys = remesh._fe_keys(data, deck, DECK)
                self.assertEqual({kind for kind, _ in keys}, kinds)

        face = Entity("FACE", 5)
        base = SimpleNamespace(GetFaceArea=lambda entity: 4.0)
        snapshot = {
            "macro_face_ids": [5], "macro": {"id": 5},
            "fields": {"PID": 3, "Frozen": "NO"},
        }
        with patch.object(remesh.meshing, "_face_snapshot",
                          return_value=(face, snapshot, [10])), \
                patch.object(remesh.guards, "_card_fields",
                             return_value=("PID", "Frozen")), \
                patch.object(remesh.native, "_read_elements", return_value=[
                    {"id": 10, "type": "CQUAD4", "nodes": [1, 2, 3, 4],
                     "property_id": 3}
                ]) as read_elements:
            records, faces = remesh._capture_membership(
                base, object(), DECK, DECK.ABAQUS, [5]
            )
        self.assertTrue(records[0]["membership_complete"])
        self.assertEqual(faces, {5: face})
        read_elements.assert_called_once_with(
            base, DECK.ABAQUS, "SHELL", [10], {"CQUAD4", "CTRIA3"}
        )

    def test_length_mode_reuses_deck_aware_definition_and_fe_protection(self):
        for deck in (DECK.NASTRAN, DECK.ABAQUS, DECK.LSDYNA, DECK.ANSYS, DECK.OPTISTRUCT, DECK.NXNASTRAN):
            cards = remesh.mesh_cards(deck, DECK)
            rows = {
                ("FACE", 5): {"assignments": {"__part__": 3, "__prop__": 7}},
                (cards.shell_type, 10): {
                    **deck_shell(deck), "part_id": 3,
                },
            }
            for ident in (1, 2, 3, 4):
                rows[(cards.node_type, ident)] = deck_node(deck, ident)
            records = [{
                "face_id": 5,
                "shells": [{"id": 10, "property_id": 7}],
            }]
            data = {"shell_ids": [10], "node_ids": [1, 2, 3, 4]}
            with self.subTest(deck=deck):
                surface_remesh_by_length._check_definitions(
                    rows, records, data, deck, DECK
                )
                self.assertEqual(
                    surface_remesh_by_length._fe_keys(data, deck, DECK),
                    remesh._fe_keys(data, deck, DECK),
                )

    def test_replacement_audit_accepts_reused_and_new_ids(self):
        for reuse in (False, True):
            prepared, after, data = audit_case(reuse)
            changes, interior = remesh._audit(prepared, after, data, {}, 1, DECK)
            self.assertEqual(interior, {9 if reuse else 11})
            self.assertEqual(changes, [])

    def test_replacement_audit_protects_cad_boundary_and_outside_fe(self):
        for change in ("cad", "grid", "outside_fe", "extra", "stale_interior"):
            prepared, after, data = audit_case()
            if change == "cad": after["cad_sha256"] = "c"*64
            elif change == "grid": next(r for r in after["entities"] if r["entity"] == {"type": "GRID", "id": 1})["fields"]["X1"] = 1e-10
            elif change == "outside_fe": after["entities"][-3]["fields"]["PID"] = 99
            elif change == "extra": after["entities"].append(_row("SHELL", 100))
            else: after["entities"].append(_row("GRID", 9))
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                remesh._audit(prepared, after, data, {}, 1, DECK)

    def test_reference_index_uses_actual_entity_refs_not_matching_numbers(self):
        entity = Entity("LOAD", 2)
        entity.card_fields = lambda deck: ["numeric", "reference"]
        entity.get_entity_values = lambda deck, fields: {"numeric": 10, "reference": Entity("PSHELL", 10)}
        snapshot = {"entities": [_row("LOAD", 2)]}
        self.base.CollectEntities = lambda *a, **kw: [entity]
        with patch.object(self.base, "GetEntity", side_effect=AssertionError("unsafe handle reacquisition")):
            self.assertEqual(remesh._reference_index(self.base, 1, snapshot, {("SHELL", 10)}, DECK),
                             {("LOAD", 2): [("PSHELL", 10)]})
            entity.get_entity_values = lambda deck, fields: {"numeric": 0, "reference": [Entity("SHELL", 10)]}
            with self.assertRaisesRegex(ValueError, "external entity"):
                remesh._reference_index(self.base, 1, snapshot, {("SHELL", 10)}, DECK)

    def test_set_members_and_missing_reference_fields_block_replacement(self):
        entity = Entity("SET", 2)
        entity.card_fields = lambda deck: ["SID"]
        entity.get_entity_values = lambda deck, fields: {"SID": 2}
        self.base.CollectEntities = lambda d, e, k, *a, **kw: [entity] if k == "__ALL_ENTITIES__" else [Entity(k, 10)] if k == "SHELL" else []
        with patch.object(self.base, "GetEntity", side_effect=AssertionError("unsafe handle reacquisition")):
            with self.assertRaisesRegex(ValueError, "external entity"):
                remesh._reference_index(
                    self.base, 1, {"entities": [_row("SET", 2)]}, {("SHELL", 10)}, DECK
                )
            entity.get_entity_values = lambda deck, fields: {}
            with self.assertRaisesRegex(ValueError, "incomplete"):
                remesh._reference_index(
                    self.base, 1, {"entities": [_row("SET", 2)]}, set(), DECK
                )

    def test_connections_and_include_rejected_before_any_card_scan_or_backup(self):
        for kind in ("SpotweldPoint_Type", "Bolt_Type", "CONNECTOR_ENTITY", "FutureConnection", "INCLUDE"):
            entity = Entity(kind, 2)
            entity.card_fields = Mock(side_effect=AssertionError("unsafe card scan"))
            self.base.TypesInCategory = lambda *a: ["FutureConnection"]
            self.base.CollectEntities = lambda *a, **kw: [entity]
            with patch.object(remesh.native, "_check_structured_deck"), patch.object(remesh.guards, "_execution_context"), \
                    patch.object(remesh.mesh_scope, "capture") as scope, \
                    patch.object(remesh.native, "_verify_backup") as backup:
                result = remesh.apply(self.state, self.base, self.mesh, None, None, request())
            with self.subTest(kind=kind):
                self.assertFalse(result["ok"]); self.assertFalse(result["possible_effects"])
                self.assertIn("containing", result["error"])
                entity.card_fields.assert_not_called(); backup.assert_not_called(); scope.assert_not_called()
        self.mesh.RemeshShells.assert_not_called()

    def test_unavailable_membership_or_changed_reference_inventory_is_not_empty(self):
        self.base.TypesInCategory = lambda *a: None
        with self.assertRaises(RuntimeError):
            remesh._membership_gate(self.base, 1)
        with self.assertRaisesRegex(RuntimeError, "inventory changed"):
            remesh._reference_index(
                self.base, 1, {"entities": [_row("LOAD", 2)]}, set(), DECK
            )

    def test_free_and_mapped_call_native_once_without_predeletion(self):
        prepared = {"context": {}, "old_shell_ids": [10], "source_faces": [{"entity": Entity("FACE", 5)}]}
        with patch.object(remesh.guards, "_same_context"):
            for mode in ("FREE", "mapped"):
                clean = remesh.normalize(request()); clean["remesh"]["algorithm"] = mode
                result = {}
                remesh._invoke(
                    self.state, self.base, self.mesh, DECK, clean, prepared, result
                )
                self.assertTrue(result["api_called"])
        self.mesh.RemeshShells.assert_called_once()
        self.mesh.Create4SidedMesh.assert_called_once()
        kw = self.mesh.Create4SidedMesh.call_args.kwargs
        self.assertFalse(kw["only_unmeshed"])
        self.assertTrue(kw["protect_selection_bounds"])
        self.assertEqual(kw["spacing"], "off")

    def test_stale_scope_rejected_before_snapshot_backup_or_native(self):
        with patch.object(remesh.native, "_check_structured_deck"), patch.object(remesh.guards, "_execution_context"), \
                patch.object(remesh.mesh_scope, "capture", return_value={"scope_sha256": "c"*64}), \
                patch.object(remesh.seeds, "_guard_snapshot") as snapshot, \
                patch.object(remesh.native, "_verify_backup") as backup:
            result = remesh.apply(self.state, self.base, self.mesh, None, None, request())
        self.assertFalse(result["ok"]); self.assertFalse(result["possible_effects"])
        self.assertIn("stale", result["error"])
        snapshot.assert_not_called(); backup.assert_not_called(); self.mesh.RemeshShells.assert_not_called()

    def test_native_exception_is_observed_but_never_retried_or_reported_success(self):
        prepared = {"context": {}, "before": {}, "backup": ("new.ansa",)}
        calls = []
        def context(state, base, mesh, length, callback, result, **kw):
            result["restored"] = True
            callback()
        def invoke(*args):
            args[-1]["api_called"] = True
            calls.append(1)
            raise RuntimeError("lost native reply")
        with ExitStack() as stack:
            for owner, name, value in ((remesh, "_preflight", prepared), (remesh.native, "_verify_backup", {}),
                (remesh.guards, "_same_context", None), (remesh.seeds, "_guard_snapshot", {}),
                (remesh.mesh_scope, "capture", {"scope_sha256": "a"*64}), (remesh, "_materialize", prepared),
                (remesh.meshing, "_face_snapshot", (None, {}, []))):
                stack.enter_context(patch.object(owner, name, return_value=value))
            stack.enter_context(patch.object(remesh.meshing_context, "run_with_context", side_effect=context))
            stack.enter_context(patch.object(remesh, "_invoke", side_effect=invoke))
            verify = stack.enter_context(patch.object(remesh, "_verify"))
            result = remesh.apply(self.state, self.base, self.mesh, None, None, request())
        self.assertEqual(calls, [1]); verify.assert_called_once()
        self.assertFalse(result["ok"]); self.assertTrue(result["recovery_required"])
        self.assertTrue(result["original_operation_must_be_queried"])
        self.assertIn("lost native reply", result["error"])


if __name__ == "__main__":
    unittest.main()
