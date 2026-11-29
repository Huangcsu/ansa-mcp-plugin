"""Targeted checks for the controlled existing Batch Mesh Session runner."""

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

from ansa_mcp_bridge.operations import batchmesh_run as run
from ansa_mcp_bridge.operations import entity_catalog as catalog
from ansa_mcp_plugin.mcp import batchmesh_run as run_mcp
from ansa_mcp_plugin.mcp.schemas import ToolResult
from tests.unit.test_volume_meshing import FakeState


class FakeEntity:
    def __init__(self, entity_type, entity_id, fields):
        self._type = entity_type
        self._id = entity_id
        self.fields = dict(fields)

    def card_fields(self, deck):
        return list(self.fields)


class FakeFeatureHandler:
    def __init__(self, base):
        self.base = base

    def get_features_of_part(self, part):
        return list(self.base.features_by_part.get((part._type, part._id), []))


class FakeBase:
    Entity = FakeEntity

    def __init__(self, current):
        self.database_path = Path(current)
        self.database_path.write_bytes(b"current model")
        self.entities = {}
        self.part_members = {}
        self.feature_contents = {}
        self.features_by_part = {}
        self.face_shells = {}
        self.save_calls = []

    def add(self, entity_type, entity_id, **fields):
        entity = FakeEntity(entity_type, entity_id, fields)
        self.entities[(entity_type, entity_id)] = entity
        return entity

    def DataBaseName(self):
        return str(self.database_path)

    def CurrentDeck(self):
        return 1

    def SaveAs(self, path, silent=True):
        self.save_calls.append((path, silent))
        Path(path).write_bytes(b"backup")
        return 0

    def GetEntityCardValues(self, deck, entity, fields):
        available = {"__id__": entity._id, "__type__": entity._type, **entity.fields}
        return {name: deepcopy(available[name]) for name in fields if name in available}

    def GetEntity(self, deck, entity_type, entity_id):
        return self.entities.get((entity_type, entity_id))

    def CollectEntities(
        self,
        deck,
        containers,
        search_type,
        recursive=False,
        filter_visible=False,
        hidden_entities=True,
    ):
        if containers is None:
            values = list(self.entities.values())
            if search_type == "__ALL_ENTITIES__":
                return values
            if search_type == "__ELEMENTS__":
                return [item for item in values if item._type in run._ELEMENT_TYPES]
            return [item for item in values if item._type == search_type]
        key = (containers._type, containers._id)
        if key in self.part_members:
            members = list(self.part_members[key])
            if search_type == "SHELL" and key in {
                ("ANSAPART", 1),
                ("ANSAPART", 4),
            }:
                # Native 2026.1 can report zero for this direct query even when
                # __ALL_ENTITIES__ and native scope expose the generated SHELL.
                return []
        else:
            members = list(self.feature_contents.get(key, []))
        if search_type == "__ALL_ENTITIES__":
            return members
        if search_type == "__ELEMENTS__":
            return [item for item in members if item._type in run._ELEMENT_TYPES]
        return [item for item in members if item._type == search_type]

    def FeatureHandler(self, parts):
        return FakeFeatureHandler(self)

    def GetFaceMacro(self, face):
        return face

    def BCSettingsGetValues(self, fields):
        return self.mesh_settings.copy()


class FakeMesh:
    def __init__(self, base):
        self.base = base
        self.mesh_params = {"element_type": "Mixed", "target_length": "10"}
        self.quality = {"active_rows": "0"}

    def SaveMeshParams(self, filename):
        Path(filename).write_text(
            "".join(f"{key}={value}\n" for key, value in sorted(self.mesh_params.items())),
            encoding="utf-8",
        )
        return 1

    def ReadMeshParams(self, filename):
        for line in Path(filename).read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            self.mesh_params[key] = value
        return 1

    def SaveQualityCriteria(self, filename):
        Path(filename).write_text(
            "".join(f"{key}={value}\n" for key, value in sorted(self.quality.items())),
            encoding="utf-8",
        )
        return 1

    def ReadQualityCriteria(self, filename):
        for line in Path(filename).read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            self.quality[key] = value
        return 1

    def GetMacroShells(self, macros):
        face = macros[0]
        return [
            self.base.entities[("SHELL", shell_id)]
            for shell_id in self.base.face_shells.get(face._id, [])
        ]


class FakeBatchMesh:
    def __init__(self, base, session_entity):
        self.base = base
        self.session_entity = session_entity
        self.parts = [
            base.entities[("ANSAPART", 1)],
            base.entities[("ANSAPART", 4)],
        ]
        self.active = True
        self.mode = "success"
        self.run_calls = []
        self.export_stable = "stable"
        self.parameters = {
            "bm_features_handling": "Keep",
            "existing_mesh_treatment": "Erase",
            "element_type": "Mixed",
            "target_element_length": "10",
            "macro_perimeters": "Keep",
            "orientation_definition": "Keep",
            "recognize_holes_2d": "true",
            "treat_holes_2d": "true",
            "recognize_holes_3d": "false",
            "treat_holes_3d": "false",
            "treat_fillets": "false",
            "treat_chamfers": "false",
            "rule_hole_2d": ["shape=round"],
            "treatment_hole_2d": ["rows||2"],
            "rule_hole_3d": ["default = true || active = true || treatment = 8"],
            "treatment_hole_3d": ["8 || defeaturing = false || zones = false"],
            "create_perims_on_zones": "false",
            "rule_fillet": ["radius<3"],
            "treatment_fillet": ["rows||2", "defeaturing=true"],
            "rule_chamfer": ["width<2"],
            "treatment_chamfer": ["defeaturing=true"],
            "treat_flanges_2d": "false",
            "rule_flange_2d": ["default = true || treatment = 5"],
            "treatment_flange_2d": ["5 || name = none"],
            "treat_stamps": "false",
            "stamps_apply_dm_representation": "off",
            "rule_stamp": ["default = true || treatment = 6"],
            "treatment_stamp": ["6 || name = none || defeaturing = false"],
            "treat_special_perimeters": "false",
            "rule_special_perimeter": ["default = true || treatment = 10"],
            "treatment_special_perimeter": ["10 || name = none || zones = false"],
        }

    def GetPartsFromSession(self, session_entity):
        return list(self.parts)

    def GetSessionParameters(self, session_entity, fields):
        result = {}
        for name in fields:
            value = self.parameters[name]
            if name in run.session_params.REPEATED_PARAMETERS and type(value) is list:
                value = value[0] if len(value) == 1 else list(value)
            result[name] = deepcopy(value)
        return result

    def GetBatchMeshItemActiveState(self, session_entity):
        return self.active

    def SaveSessionMeshParams(self, session_entity, filename):
        lines = []
        for name, value in sorted(self.parameters.items()):
            rows = value if type(value) is list else [value]
            lines.extend(f"{name}={row}" for row in rows)
        lines.append(f"unlisted_parameter={self.export_stable}")
        Path(filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1

    def SaveSessionQualityCriteria(self, session_entity, filename):
        Path(filename).write_text("session_quality=stable\n", encoding="utf-8")
        return 1

    def _add_mesh(self):
        shell = self.base.add(
            "SHELL",
            501,
            type="CTRIA3",
            EID=501,
            PID=1,
            G1=601,
            G2=602,
            G3=603,
            __part__=1,
        )
        grids = [
            self.base.add("GRID", node_id, NID=node_id, CP=0, X1=float(index), X2=0.0, X3=0.0)
            for index, node_id in enumerate((601, 602, 603))
        ]
        self.base.part_members[("ANSAPART", 1)].append(shell)
        self.base.face_shells[11].append(501)
        return shell, grids

    def RunSession(self, session_entity, time_limit, ret_ents):
        self.run_calls.append((session_entity, time_limit, ret_ents))
        if self.mode == "outside_change":
            self.base.entities[("GRID", 900)].fields["X1"] = 99.0
        if self.mode == "outside_feature":
            feature = self.base.entities[("HOLE 2D", 101)]
            self.base.features_by_part[("ANSAPART", 2)] = [feature]
        if self.mode == "part_name_change":
            self.base.entities[("ANSAPART", 1)].fields["Name"] = "renamed"
        if self.mode == "target_topology_change":
            part = self.base.entities[("ANSAPART", 1)]
            part.fields.update(
                {
                    "Area": 1.0,
                    "Mass": 2.0,
                    "COG x": 3.0,
                    "Representation": "Untitled",
                }
            )
            self.base.entities[("CONS", 111)].fields["Num. of Nodes"] = 64
            self.base.entities[("HOLE 2D", 101)].fields["Diam./Size"] = 11.98
            replacement = self.base.add(
                "CONS", 112, Name="replacement", **{"Num. of Nodes": 64}
            )
            self.base.part_members[("ANSAPART", 1)].append(replacement)
            self.base.feature_contents[("HOLE 2D", 101)].append(replacement)
            removed = self.base.entities.pop(("HOT POINT", 201))
            self.base.part_members[("ANSAPART", 1)].remove(removed)
            self.base.feature_contents[("HOLE 2D", 101)].remove(removed)
        if self.mode in {"chamfer_split", "chamfer_split_outside", "chamfer_split_shared_existing"}:
            target_members = self.base.part_members[("ANSAPART", 1)]
            original_face = self.base.entities[("FACE", 11)]
            original_face.fields["Name"] = "first split face"
            new_face = self.base.add("FACE", 12, Name="second split face")
            target_members.extend((new_face, self.base.add("CONS", 112, Name="split edge")))
            feature = self.base.entities.pop(("CHAMFER", 5))
            self.base.features_by_part[("ANSAPART", 1)].remove(feature)
            self.base.feature_contents.pop(("CHAMFER", 5))
            self.base.face_shells[12] = self.base.face_shells[11]
            if self.mode == "chamfer_split_outside":
                self.base.part_members[("ANSAPART", 2)].append(new_face)
            if self.mode == "chamfer_split_shared_existing":
                target_members.append(self.base.entities[("FACE", 21)])
        self._add_mesh()
        if self.mode == "raise_with_fe":
            raise RuntimeError("native run raised after creating FE")
        if self.mode == "context_change":
            self.state.epoch = 2
        if self.mode == "abort_with_fe":
            return {"return": -1, "forcing_mesh_ids": []}
        return {"return": 1, "forcing_mesh_ids": []}


class BatchMeshRunChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = FakeBase(self.root / "current.ansa")
        self.base.mesh_settings = {
            "mesh_change_option": "Keep",
            "element_type": "Mixed",
            "element_order": "First",
            "target_element_length": "10",
        }
        for part_id in (1, 2, 4):
            self.base.add(
                "ANSAPART",
                part_id,
                Name=f"Part {part_id}",
                Area=1.0,
                Mass=2.0,
                **{"COG x": 3.0},
                Representation="",
                **{"Features Status": "Recognized" if part_id != 2 else "Not Recognized"},
            )
            self.base.part_members[("ANSAPART", part_id)] = []
        for face_id, cons_id, feature_id in ((11, 111, 101), (41, 411, 401)):
            part_id = 1 if face_id == 11 else 4
            face = self.base.add("FACE", face_id, Name=f"FACE {face_id}")
            cons = self.base.add("CONS", cons_id, Name=f"CONS {cons_id}")
            feature = self.base.add("HOLE 2D", feature_id, Id=feature_id, **{"Diam./Size": 11.95})
            self.base.part_members[("ANSAPART", part_id)].extend((face, cons))
            self.base.features_by_part[("ANSAPART", part_id)] = [feature]
            self.base.feature_contents[("HOLE 2D", feature_id)] = [face, cons]
            self.base.face_shells[face_id] = []
        hot_point = self.base.add("HOT POINT", 201, Name="hole endpoint")
        self.base.part_members[("ANSAPART", 1)].append(hot_point)
        self.base.feature_contents[("HOLE 2D", 101)].append(hot_point)
        outside_shell = self.base.add("SHELL", 900, type="CQUAD4", EID=900, PID=2)
        outside_grids = [
            self.base.add("GRID", node_id, NID=node_id, CP=0, X1=1.0, X2=0.0, X3=0.0)
            for node_id in (900, 901)
        ]
        self.base.part_members[("ANSAPART", 2)].extend((outside_shell, *outside_grids))
        self.session_entity = self.base.add(
            "BATCH_MESH_SESSION", 3, Name="two-ready", Status="Idle"
        )
        self.mesh = FakeMesh(self.base)
        self.batchmesh = FakeBatchMesh(self.base, self.session_entity)
        self.ansa = types.ModuleType("ansa")
        self.ansa.base = self.base
        self.ansa.mesh = self.mesh
        self.ansa.batchmesh = self.batchmesh
        self.ansa.constants = types.SimpleNamespace(NASTRAN=1)
        module_patch = patch.dict(sys.modules, {"ansa": self.ansa})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        self.state = FakeState(self.base)
        self.state.session_dir = str(self.root)
        self.batchmesh.state = self.state
        scope_patch = patch.object(run.native, "_capture_scope", side_effect=self.capture_scope)
        scope_patch.start()
        self.addCleanup(scope_patch.stop)
        self.common = {
            "deck": 1,
            "session_id": 3,
            "part_ids": [1, 4],
            "time_limit_minutes": 1,
        }

    def capture_scope(self, base, deck):
        rows = []
        for entity in base.entities.values():
            if entity._type == "BATCH_MESH_SESSION":
                continue
            fields = deepcopy(entity.fields)
            row = {
                "entity": catalog._entity_reference(base, deck, entity),
                "card_fields": list(entity.fields),
                "fields": fields,
            }
            if entity._type in {"SHELL", "SOLID"}:
                row["part_id"] = fields.get("__part__")
            rows.append(row)
        return {"complete": True, "deck": deck, "entities": rows}

    def plan(self):
        return run.execute(self.state, "batchmesh_run_plan", self.common)

    def apply(self, plan):
        return run.execute(
            self.state,
            "batchmesh_run_apply",
            {
                **self.common,
                "expected_plan_sha256": plan["plan_sha256"],
                "backup_path": str(self.root / "backup.ansa"),
            },
        )

    def test_chamfer_off_is_allowed_but_active_or_ambiguous_defeaturing_is_blocked(self):
        parameters = {**self.batchmesh.parameters, "treat_chamfers": "true"}
        off = "4 || defeaturing = true || defeaturing_option = off"
        parameters["treatment_chamfer"] = [off]
        self.assertIsNone(run._enabled_defeaturing(parameters, f"treatment_chamfer = {off}"))
        self.assertEqual(run._enabled_defeaturing(parameters, f"treatment_chamfer = {off.replace('off', 'split')}"), "chamfer")
        self.assertEqual(run._enabled_defeaturing(parameters, f"treatment_chamfer = {off} || defeaturing_option = sharpen"), "chamfer")
        self.assertEqual(run._enabled_defeaturing(parameters, f"treatment_chamfer = {off.replace('off', 'split')}",
                                                  allow_chamfer_sharpen=True), "chamfer")
        parameters["treat_stamps"] = "true"
        parameters["treatment_stamp"] = "6 || defeaturing = true || defeaturing_option = remove"
        self.assertEqual(run._enabled_defeaturing(parameters, ""), "stamp")

    def test_chamfer_sharpen_requires_explicit_authorization_and_lists_target_faces(self):
        feature = self.base.add("CHAMFER", 5, Id=5)
        self.base.features_by_part[("ANSAPART", 1)].append(feature)
        self.base.feature_contents[("CHAMFER", 5)] = [self.base.entities[("FACE", 11)]]
        self.batchmesh.parameters.update({
            "treat_chamfers": "true",
            "rule_chamfer": ["default = true || active = true || treatment = 4"],
            "treatment_chamfer": ["4 || defeaturing = true || defeaturing_option = sharpen"],
        })
        with self.assertRaisesRegex(ValueError, "enabled chamfer"):
            self.plan()
        self.common["allow_chamfer_sharpen"] = True
        with self.assertRaisesRegex(ValueError, "allow_target_topology_changes=true"):
            self.plan()
        self.assertEqual(self.batchmesh.run_calls, [])
        self.assertEqual(self.base.save_calls, [])

        self.common["allow_target_topology_changes"] = True
        plan = self.plan()
        target = [{"part_id": 1, "feature_id": 5, "face_ids": [11]}]
        self.assertEqual(plan["preconditions"]["chamfer_sharpen_candidates"], target)
        result = self.apply(plan)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["chamfer_sharpen_candidates"], target)
        self.assertTrue(result["outside_scope_verified"])

    def prepare_chamfer_split(self):
        feature = self.base.add("CHAMFER", 5, Id=5)
        self.base.features_by_part[("ANSAPART", 1)].append(feature)
        self.base.feature_contents[("CHAMFER", 5)] = [self.base.entities[("FACE", 11)]]
        self.batchmesh.parameters.update({
            "treat_chamfers": "true",
            "rule_chamfer": ["default = true || active = true || treatment = 4"],
            "treatment_chamfer": ["4 || defeaturing = true || defeaturing_option = split"],
        })
        self.common["allow_chamfer_split"] = True

    def test_chamfer_split_requires_its_own_authorization_in_plan_and_apply(self):
        self.prepare_chamfer_split()
        with self.assertRaisesRegex(ValueError, "allow_target_topology_changes=true"):
            self.plan()

        self.common["allow_target_topology_changes"] = True
        plan = self.plan()
        target = [{"part_id": 1, "feature_id": 5, "face_ids": [11]}]
        self.assertEqual(plan["preconditions"]["chamfer_split_candidates"], target)
        self.assertEqual(plan["preconditions"]["chamfer_sharpen_candidates"], [])

        self.common["allow_chamfer_split"] = False
        self.common["allow_chamfer_sharpen"] = True
        with self.assertRaisesRegex(ValueError, "enabled chamfer"):
            self.apply(plan)
        self.assertEqual(self.batchmesh.run_calls, [])
        self.assertEqual(self.base.save_calls, [])

        self.common["allow_chamfer_sharpen"] = False
        self.common["allow_chamfer_split"] = True
        self.batchmesh.mode = "chamfer_split"
        result = self.apply(plan)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["chamfer_split_candidates"], target)
        self.assertTrue(result["outside_scope_verified"])
        self.assertEqual(result["new_element_ids"], [501])
        changes = result["target_topology_changes"]
        self.assertIn({"type": "FACE", "id": 11}, changes["changed"])
        self.assertIn({"type": "FACE", "id": 12}, changes["added"])
        self.assertIn({"type": "CHAMFER", "id": 5}, changes["deleted"])

    def test_chamfer_split_rejects_ambiguous_or_unreferenced_native_treatment(self):
        self.prepare_chamfer_split()
        self.common["allow_target_topology_changes"] = True
        parameters = deepcopy(self.batchmesh.parameters)
        rule = parameters["rule_chamfer"][0]
        treatment = parameters["treatment_chamfer"][0]
        for extra, message in (
            ({"treatment_chamfer": [treatment, treatment]}, "unreadable native chamfer Treatment ID"),
            ({"rule_chamfer": [rule.replace("= 4", "= 999")]}, "unresolved native chamfer rule"),
            ({"rule_chamfer": [rule.replace("active = true", "active = false")]}, "requires an active native rule"),
        ):
            with self.subTest(extra=extra):
                self.batchmesh.parameters = {**parameters, **extra}
                with self.assertRaisesRegex(ValueError, message):
                    self.plan()

        self.batchmesh.parameters = parameters
        self.batchmesh.export_stable = "stable\nrule_chamfer = invalid"
        with self.assertRaisesRegex(ValueError, "unreadable native Batch Mesh compound field"):
            self.plan()

        self.batchmesh.export_stable = "stable"
        self.assertEqual(self.batchmesh.run_calls, [])
        self.assertEqual(self.base.save_calls, [])

    def test_chamfer_split_rejects_output_shared_with_outside_part(self):
        for mode, reason in (
            ("chamfer_split_outside", "entity membership changed outside target: ANSAPART 2"),
            ("chamfer_split_shared_existing", "target entities are now shared with an outside Part: FACE 21"),
        ):
            with self.subTest(mode=mode):
                self.setUp()
                self.prepare_chamfer_split()
                outside_face = self.base.add("FACE", 21, Name="outside face")
                self.base.part_members[("ANSAPART", 2)].append(outside_face)
                self.base.face_shells[21] = []
                self.common["allow_target_topology_changes"] = True
                plan = self.plan()
                self.batchmesh.mode = mode
                result = self.apply(plan)
                self.assertFalse(result["ok"])
                self.assertFalse(result["scope_verified"])
                self.assertFalse(result["outside_scope_verified"])
                self.assertIn(reason, result["errors"])

    def test_hole_3d_run_checks_opening_tier_priority_and_existing_protections(self):
        parameters = self.batchmesh.parameters
        parameters["treat_holes_3d"] = "true"
        parameters["rule_hole_3d"].insert(0, run.session_params._compound_line({
            **run.session_params.STRAIGHT_THROUGH_HOLE_FILTER, "diameter": "7.0-9.0", "treatment": "9",
        }))
        treatment = "9 || defeaturing = false || zones = true"
        parameters["treatment_hole_3d"].append(treatment.replace("false", "true"))
        feature = self.base.add("HOLE 3D", 301, Straight="YES", Blind="NO", **{"Diameter 1": 8.0, "Diameter 2": 8.0})
        self.base.features_by_part[("ANSAPART", 1)].append(feature)
        self.base.feature_contents[("HOLE 3D", 301)] = [self.base.entities[("FACE", 11)]]

        with self.assertRaisesRegex(ValueError, "enabled hole_3d"):
            self.plan()
        parameters["treatment_hole_3d"][-1] = treatment
        parameters["create_perims_on_zones"] = "true"
        with self.assertRaisesRegex(ValueError, "create_perims_on_zones=false"):
            self.plan()
        parameters["create_perims_on_zones"] = "false"
        with self.assertRaisesRegex(ValueError, "require allow_target_topology_changes=true"):
            self.plan()
        self.common["allow_target_topology_changes"] = True
        feature.fields["Diameter 1"] = 12.0
        with self.assertRaisesRegex(ValueError, "same first diameter tier"):
            self.plan()
        common_tier = run.session_params._compound_line({
            **run.session_params.STRAIGHT_THROUGH_HOLE_FILTER, "diameter": "7.0-13.0", "treatment": "10",
        })
        parameters["treatment_hole_3d"].append("10 || defeaturing = false || zones = true")
        parameters["rule_hole_3d"].insert(1, common_tier)
        with self.assertRaisesRegex(ValueError, "same first diameter tier"):
            self.plan()
        parameters["rule_hole_3d"].remove(common_tier)
        parameters["rule_hole_3d"].insert(0, common_tier)
        self.assertIn("treat_holes_3d", self.plan()["preconditions"]["enabled_feature_treatments"])
        feature.fields["Diameter 1"] = 8.0
        self.assertIn("treat_holes_3d", self.plan()["preconditions"]["enabled_feature_treatments"])
        self.assertEqual(self.batchmesh.run_calls, [])
        self.assertEqual(self.base.save_calls, [])

    def test_plan_apply_success_uses_capture_part_id_and_macro_shell_ownership(self):
        plan = self.plan()
        self.assertTrue(plan["session_active"])
        result = self.apply(plan)

        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["mesh_generated"])
        self.assertEqual(result["new_element_ids"], [501])
        self.assertEqual(result["new_node_ids"], [601, 602, 603])
        self.assertEqual(result["new_node_ids"], result["new_grid_ids"])
        self.assertEqual(result["element_type_counts"], {"CTRIA3": 1})
        self.assertEqual(result["quality_status"], "not_evaluated")
        self.assertEqual(len(self.batchmesh.run_calls), 1)
        self.assertEqual(len(self.base.save_calls), 1)
        self.assertEqual(self.base.CollectEntities(1, self.base.entities[("ANSAPART", 1)], "SHELL"), [])
        self.assertTrue(result["configuration_restore"]["verified"])

        submitted = []

        def submit(tool, params, operation_id, expected_target, expected_model, ttl):
            submitted.append((tool, params))
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=expected_target,
                model=expected_model.model_dump(),
            ).as_mcp()

        server = FastMCP("batchmesh-run")
        run_mcp.register(server, submit)
        target = {
            "backend_id": "backend",
            "instance_id": "instance",
            "session_id": "process-session",
            "generation": 1,
        }
        asyncio.run(server.call_tool("ansa_batchmesh_run", {
            "operation_id": "run-plan",
            "expected_target": target,
            "expected_model": {"epoch": 1},
            "deck": 1,
            "session_id": 3,
            "part_ids": [1, 4],
            "action": "plan",
            "time_limit_minutes": 1,
            "allow_target_topology_changes": True,
        }))
        self.assertEqual(submitted[0][0], "batchmesh_run_plan")
        self.assertTrue(
            submitted[0][1]["allow_target_topology_changes"]
        )
        self.assertNotIn("allow_chamfer_split", submitted[0][1])
        model = server._tool_manager.get_tool("ansa_batchmesh_run").fn_metadata.arg_model
        with self.assertRaises(ValidationError):
            model.model_validate({
                "operation_id": "bad-time",
                "expected_target": target,
                "expected_model": {"epoch": 1},
                "deck": 1,
                "session_id": 3,
                "part_ids": [1, 4],
                "action": "plan",
                "time_limit_minutes": 0,
            })

    def test_stale_plan_rejects_before_backup_or_run(self):
        part = self.base.entities[("ANSAPART", 1)]
        original_status = part.fields["Features Status"]
        part.fields["Features Status"] = "Not Recognized"
        with self.assertRaisesRegex(ValueError, "Recognized CAD"):
            self.plan()
        part.fields["Features Status"] = original_status

        self.batchmesh.active = False
        inactive = self.plan()
        self.assertFalse(inactive["session_active"])
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.apply(inactive)
        self.assertEqual(self.base.save_calls, [])
        self.assertEqual(self.batchmesh.run_calls, [])
        self.batchmesh.active = True

        plan = self.plan()
        self.batchmesh.export_stable = "changed"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.apply(plan)
        self.assertEqual(self.base.save_calls, [])
        self.assertEqual(self.batchmesh.run_calls, [])

    def test_abort_or_exception_with_real_fe_returns_partial_and_readback(self):
        for mode in ("abort_with_fe", "raise_with_fe", "context_change"):
            with self.subTest(mode=mode):
                self.setUp()
                self.batchmesh.mode = mode
                result = self.apply(self.plan())
                self.assertFalse(result["ok"])
                self.assertTrue(result["partial"])
                self.assertEqual(result["status"], "partial")
                self.assertTrue(result["mesh_generated"])
                self.assertTrue(result["possible_effects"])
                self.assertTrue(result["recovery_required"])
                self.assertEqual(result["new_element_ids"], [501])
                self.assertIn("session_readback", result)
                if mode == "context_change":
                    self.assertFalse(result["context_verified"])

    def test_outside_change_fails_even_when_run_creates_target_fe(self):
        for mode, reason in (
            ("outside_change", "outside target"),
            ("outside_feature", "HOLE 2D 101 now belongs to an outside Part"),
        ):
            with self.subTest(mode=mode):
                self.setUp()
                self.common["allow_target_topology_changes"] = True
                self.batchmesh.mode = mode
                result = self.apply(self.plan())
                self.assertFalse(result["ok"])
                self.assertTrue(result["mesh_generated"])
                self.assertFalse(result["scope_verified"])
                self.assertFalse(result["outside_scope_verified"])
                self.assertIn(reason, result["error"])

    def test_stamp_derived_fields_only_are_allowed_in_explicit_target_scope(self):
        stamp = self.base.add("STAMP", 1, Id=1, Size=24., Top="U", Height=6., Name="stamp")
        self.base.features_by_part[("ANSAPART", 1)].append(stamp)
        self.base.feature_contents[("STAMP", 1)] = [self.base.entities[("FACE", 11)]]
        before = run._model_snapshot(self.base, self.mesh, 1, [1, 4])
        self.batchmesh._add_mesh()
        stamp.fields.update(Size=23.66, Top="Flat")
        derived = run._model_snapshot(self.base, self.mesh, 1, [1, 4])
        allowed = run._scope_audit(before, derived, node_type="GRID", allow_target_topology_changes=True)
        self.assertNotIn("target STAMP 1 changed", allowed["errors"])
        strict = run._scope_audit(before, derived, node_type="GRID")
        self.assertIn("target STAMP 1 changed", strict["errors"])

        stamp.fields["Name"] = "changed"
        renamed = run._model_snapshot(self.base, self.mesh, 1, [1, 4])
        rejected = run._scope_audit(before, renamed, node_type="GRID", allow_target_topology_changes=True)
        self.assertIn("target STAMP 1 changed", rejected["errors"])

    def test_explicit_target_topology_permission_reports_native_changes(self):
        self.batchmesh.mode = "target_topology_change"
        strict = self.apply(self.plan())
        self.assertFalse(strict["ok"])
        self.assertFalse(strict["scope_verified"])
        self.assertFalse(strict["target_geometry_verified"])

        self.setUp()
        self.batchmesh.mode = "target_topology_change"
        self.base.entities[("ANSAPART", 1)].fields["Representation"] = "translated_cad"
        self.common["allow_target_topology_changes"] = True
        result = self.apply(self.plan())

        self.assertTrue(result["ok"], result["error"])
        self.assertFalse(result["target_geometry_verified"])
        self.assertEqual(result["geometry_status"], "not_verified")
        changes = result["target_topology_changes"]
        self.assertGreater(changes["counts"]["added"], 0)
        self.assertEqual(changes["counts"]["deleted"], 1)
        self.assertGreaterEqual(changes["counts"]["changed"], 1)
        self.assertIn(
            {"type": "CONS", "id": 111},
            changes["changed"],
        )
        self.assertIn({"type": "HOLE 2D", "id": 101}, changes["changed"])
        self.assertIn(
            {"type": "HOT POINT", "id": 201},
            changes["deleted"],
        )
        self.assertIn(
            {
                "entity": {"type": "ANSAPART", "id": 1},
                "field": "Representation",
                "before": "translated_cad",
                "after": "Untitled",
            },
            changes["part_field_changes"],
        )

    def test_part_name_change_fails_even_with_topology_permission(self):
        self.batchmesh.mode = "part_name_change"
        self.common["allow_target_topology_changes"] = True
        result = self.apply(self.plan())

        self.assertFalse(result["ok"])
        self.assertFalse(result["scope_verified"])
        self.assertIn("Name or engineering definition", result["error"])


if __name__ == "__main__":
    unittest.main()
