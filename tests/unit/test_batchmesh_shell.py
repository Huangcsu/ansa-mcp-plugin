"""Composite checks for one-task Batch Mesh shell execution."""

import asyncio
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from mcp.server.fastmcp import FastMCP

from ansa_mcp_bridge.operations import batchmesh_run as run
from ansa_mcp_bridge.operations import batchmesh_shell as shell
from ansa_mcp_bridge.operations import entity_catalog as catalog
from ansa_mcp_plugin.mcp import batchmesh_run as run_mcp
from ansa_mcp_plugin.mcp.schemas import ToolResult
from tests.unit.test_batchmesh_run import BatchMeshRunChecks, FakeBatchMesh


class CompositeBatchMesh(FakeBatchMesh):
    def __init__(self, base, session_entity):
        super().__init__(base, session_entity)
        self.get_new_calls = 0
        self.session_export_calls = 0
        self.parameters_by_session = {
            session_entity._id: deepcopy(self.parameters),
        }
        self.members_by_session = {
            session_entity._id: list(self.parts),
        }
        self.sessions_by_group = {30: [session_entity]}
        self.members_by_group = {30: list(self.parts)}

    def GetPartsFromSession(self, session_entity):
        return list(self.members_by_session.get(session_entity._id, []))

    def GetSessionsFromMeshingScenario(self, group):
        return list(self.sessions_by_group.get(group._id, []))

    def GetPartsFromMeshingScenario(self, group):
        return list(self.members_by_group.get(group._id, []))

    def GetSessionParameters(self, session_entity, fields):
        values = self.parameters_by_session[session_entity._id]
        result = {}
        for name in fields:
            value = values[name]
            if name in run.session_params.REPEATED_PARAMETERS and type(value) is list:
                value = value[0] if len(value) == 1 else list(value)
            result[name] = deepcopy(value)
        return result

    def SaveSessionMeshParams(self, session_entity, filename):
        self.session_export_calls += 1
        lines = []
        for name, value in sorted(
            self.parameters_by_session[session_entity._id].items()
        ):
            rows = value if type(value) is list else [value]
            lines.extend(f"{name}={row}" for row in rows)
        lines.append(f"unlisted_parameter={self.export_stable}")
        Path(filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1

    def SetSessionParameters(self, session_entity, parameters):
        self.parameters_by_session[session_entity._id].update(
            deepcopy(parameters)
        )
        return 0

    def GetNewSession(self, name):
        self.get_new_calls += 1
        group = self.base.add(
            "BATCH_MESH_SESSION_GROUP", 40, Name="Composite group"
        )
        primary = self.base.add(
            "BATCH_MESH_SESSION",
            10,
            Name=name,
            BATCH_MESH_SESSION_GROUP=40,
        )
        companion = self.base.add(
            "BATCH_MESH_SESSION",
            11,
            Name="Default_Session",
            BATCH_MESH_SESSION_GROUP=40,
        )
        self.sessions_by_group[40] = [primary, companion]
        self.members_by_group[40] = []
        for session in (primary, companion):
            self.members_by_session[session._id] = []
            self.parameters_by_session[session._id] = deepcopy(self.parameters)
        return primary

    def AddPartToSession(self, part, session):
        self.members_by_session[session._id].append(part)
        group_id = session.fields["BATCH_MESH_SESSION_GROUP"]
        self.members_by_group[group_id].append(part)
        return 1

    def _add_mesh(self):
        quad = self.base.add(
            "SHELL",
            501,
            type="CQUAD4",
            EID=501,
            PID=1,
            G1=601,
            G2=602,
            G3=603,
            G4=604,
            __part__=1,
        )
        tria = self.base.add(
            "SHELL",
            502,
            type="CTRIA3",
            EID=502,
            PID=1,
            G1=605,
            G2=606,
            G3=607,
            __part__=4,
        )
        nodes = [
            self.base.add(
                "GRID",
                node_id,
                NID=node_id,
                CP=0,
                X1=float(node_id),
                X2=0.0,
                X3=0.0,
            )
            for node_id in range(601, 608)
        ]
        self.base.part_members[("ANSAPART", 1)].append(quad)
        self.base.part_members[("ANSAPART", 4)].append(tria)
        self.base.face_shells[11].append(501)
        self.base.face_shells[41].append(502)
        return quad, tria, nodes


class BatchMeshShellChecks(unittest.TestCase):
    def capture_scope(self, base, deck):
        rows = []
        for entity in base.entities.values():
            if entity._type in {
                "BATCH_MESH_SESSION",
                "BATCH_MESH_SESSION_GROUP",
            }:
                continue
            rows.append(
                {
                    "entity": catalog._entity_reference(base, deck, entity),
                    "card_fields": list(entity.fields),
                    "fields": deepcopy(entity.fields),
                    "part_id": entity.fields.get("__part__"),
                }
            )
        return {"complete": True, "deck": deck, "entities": rows}

    def setUp(self):
        BatchMeshRunChecks.setUp(self)
        self.base.save_calls.clear()
        self.batchmesh.run_calls.clear()
        self.existing_group = self.base.add(
            "BATCH_MESH_SESSION_GROUP", 30, Name="Existing group"
        )
        self.session_entity.fields["BATCH_MESH_SESSION_GROUP"] = 30
        self.batchmesh = CompositeBatchMesh(self.base, self.session_entity)
        self.ansa.batchmesh = self.batchmesh
        self.batchmesh.state = self.state
        self.root = Path(self.state.session_dir)
        self.common = {
            "deck": 1,
            "name": "Composite shell",
            "part_ids": [1, 4],
            "target_length": 5.0,
            "element_type": "mixed",
            "allow_target_topology_changes": False,
            "time_limit_minutes": 1,
        }

    def plan(self):
        return shell.execute(
            self.state, "batchmesh_shell_plan", self.common
        )

    def apply(self, plan):
        return shell.execute(
            self.state,
            "batchmesh_shell_apply",
            {
                **self.common,
                "expected_plan_sha256": plan["plan_sha256"],
                "backup_path": str(self.root / "shell-backup.ansa"),
            },
        )

    def test_plan_allows_existing_member_without_session_export(self):
        plan = self.plan()
        self.assertEqual(
            plan["existing_sessions"],
            [
                {
                    "session_id": 3,
                    "session_name": "two-ready",
                    "part_ids": [1, 4],
                }
            ],
        )
        self.assertEqual(self.batchmesh.get_new_calls, 0)
        self.assertEqual(self.batchmesh.session_export_calls, 0)
        self.assertEqual(self.base.save_calls, [])
        self.assertEqual(self.batchmesh.run_calls, [])

    def test_existing_member_apply_uses_single_backup_and_run(self):
        plan = self.plan()
        captured_inventories = []
        captured_prepared = []
        capture = shell.creation._capture
        apply = shell.creation._apply

        def record_capture(*args, **kwargs):
            inventory = capture(*args, **kwargs)
            captured_inventories.append(inventory)
            return inventory

        def record_apply(*args, **kwargs):
            captured_prepared.append(args[5])
            return apply(*args, **kwargs)

        with patch.object(shell.creation, "_capture", side_effect=record_capture), patch.object(
            shell.creation, "_apply", side_effect=record_apply
        ):
            result = self.apply(plan)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(len(captured_prepared), 1)
        self.assertIs(captured_prepared[0], captured_inventories[-1])
        self.assertIn("scope", captured_prepared[0])
        self.assertEqual(result["session_id"], 10)
        self.assertEqual(result["native_run_calls"], 1)
        self.assertEqual(len(self.batchmesh.run_calls), 1)
        self.assertEqual(self.batchmesh.get_new_calls, 1)
        self.assertEqual(len(self.base.save_calls), 1)
        self.assertEqual(
            result["element_type_counts"],
            {"CQUAD4": 1, "CTRIA3": 1},
        )
        self.assertEqual(result["new_element_count"], 2)
        self.assertEqual(result["new_node_count"], 7)
        self.assertTrue(result["coverage_complete"])
        self.assertEqual(result["face_coverage"]["covered_face_count"], 2)
        self.assertEqual(
            [row._id for row in self.batchmesh.GetPartsFromSession(self.session_entity)],
            [1, 4],
        )
        for key in (
            "backup",
            "session_create",
            "session_config",
            "native_run_session",
            "readback",
            "restore",
            "total",
        ):
            self.assertIn(key, result["timings_ms"])

    def test_mcp_schema_accepts_integer_target_length(self):
        submitted = []

        def submit(tool, params, operation_id, target, model, ttl):
            submitted.append((tool, params))
            return ToolResult(
                ok=True,
                status="queued",
                operation_id=operation_id,
                target=target,
                model=model.model_dump(),
            ).as_mcp()

        server = FastMCP("batchmesh-shell")
        run_mcp.register(server, submit)
        target = {
            "backend_id": "backend",
            "instance_id": "instance",
            "session_id": "process-session",
            "generation": 1,
        }
        asyncio.run(
            server.call_tool(
                "ansa_batchmesh_shell",
                {
                    "operation_id": "shell-plan",
                    "expected_target": target,
                    "expected_model": {"epoch": 1},
                    **self.common,
                    "target_length": 5,
                    "action": "plan",
                },
            )
        )
        self.assertEqual(submitted[0][0], "batchmesh_shell_plan")
        self.assertEqual(submitted[0][1]["target_length"], 5.0)

    def test_session_create_failure_does_not_call_run_session(self):
        plan = self.plan()
        add = self.batchmesh.AddPartToSession
        calls = []

        def fail_second_part(part, session):
            calls.append(part._id)
            if part._id == 4:
                return 0
            return add(part, session)

        self.batchmesh.AddPartToSession = fail_second_part
        result = self.apply(plan)
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed_stage"], "session_create")
        self.assertEqual(result["native_run_calls"], 0)
        self.assertEqual(self.batchmesh.run_calls, [])
        self.assertEqual(len(self.base.save_calls), 1)
        self.assertTrue(result["possible_effects"])
        self.assertTrue(result["recovery_required"])


if __name__ == "__main__":
    unittest.main()
