"""Bounded task-history pagination and MCP query behavior."""

import json
import math
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from ansa_mcp_plugin.backend.scheduler import TaskNotFoundError, TaskScheduler
from ansa_mcp_plugin.backend.tasks import TaskStore


STATES = ("queued", "running", "succeeded", "failed", "cancelled", "expired", "unknown")


class TaskHistoryStoreChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state.sqlite3"
        self.store = TaskStore(self.path)
        self.addCleanup(lambda: self.store.close())

    @staticmethod
    def request(params=None):
        return {
            "tool": "script_execute",
            "params": {"script": "print('task')"} if params is None else params,
            "target": {"backend_id": "backend-a", "instance_id": "ansa-a",
                       "session_id": "session-a", "generation": 1},
            "model": {"epoch": 1},
            "ttl_seconds": None,
        }

    def create(self, index, params=None):
        return self.store.create(
            f"operation-{index}", self.request(params),
            {"pid": 1234, "process_start": "start", "instance_id": "ansa-a",
             "session_id": "session-a"}, None,
        )

    def test_history_page_filters_all_states_and_returns_full_records(self):
        created = [self.create(index) for index in range(len(STATES))]
        for state, record in zip(STATES, created):
            self.store._db.execute("UPDATE tasks SET state=? WHERE task_id=?", (state, record["task_id"]))

        for state, record in zip(STATES, created):
            with self.subTest(state=state):
                page = self.store.history_page(state=state)
                self.assertFalse(page["has_more"])
                self.assertIsNone(page["next_before_sequence"])
                self.assertEqual([item["task_id"] for item in page["tasks"]], [record["task_id"]])
                self.assertEqual(set(page["tasks"][0]), {
                    "task_id", "operation_id", "state", "dispatch", "cancel_pending",
                    "task", "result", "error", "acked", "timing",
                })
                self.assertIn("params", page["tasks"][0]["task"])

    def test_cursor_stays_stable_after_insert_and_store_restart(self):
        initial = [self.create(index) for index in range(5)]
        first_page = self.store.history_page(limit=2)
        first_ids = [record["task_id"] for record in first_page["tasks"]]
        self.assertEqual(first_ids, [initial[4]["task_id"], initial[3]["task_id"]])
        self.assertTrue(first_page["has_more"])
        expected_cursor = self.store._db.execute(
            "SELECT seq FROM tasks WHERE task_id=?", (first_ids[-1],)
        ).fetchone()[0]
        self.assertEqual(first_page["next_before_sequence"], expected_cursor)

        self.create(5)
        self.store.close()
        self.store = TaskStore(self.path)
        second_page = self.store.history_page(limit=2, before_sequence=first_page["next_before_sequence"])
        second_ids = [record["task_id"] for record in second_page["tasks"]]
        self.assertEqual(second_ids, [initial[2]["task_id"], initial[1]["task_id"]])
        self.assertTrue(first_page["has_more"])
        self.assertTrue(set(first_ids).isdisjoint(second_ids))
        self.assertNotIn("operation-5", [record["operation_id"] for record in second_page["tasks"]])

    def test_empty_end_pages_and_strict_history_parameters(self):
        empty = self.store.history_page()
        self.assertEqual(empty, {"tasks": [], "has_more": False, "next_before_sequence": None})
        record = self.create(1)
        only = self.store.history_page(limit=1)
        self.assertEqual([item["task_id"] for item in only["tasks"]], [record["task_id"]])
        self.assertFalse(only["has_more"])
        self.assertIsNone(only["next_before_sequence"])
        self.assertEqual(self.store.history_page(before_sequence=1)["tasks"], [])

        for limit in (True, False, 0, 101, 1.0, "1", None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.store.history_page(limit=limit)
        for state in (True, 1, "pending", "queued' OR 1=1 --"):
            with self.subTest(state=state), self.assertRaises(ValueError):
                self.store.history_page(state=state)
        for cursor in (True, False, 0, -1, 1.0, "1", 2**63):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                self.store.history_page(before_sequence=cursor)


class TaskQueryWaitChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.store = TaskStore(Path(self.temp.name) / "state.sqlite3")
        self.addCleanup(self.store.close)

    @staticmethod
    def request():
        return {
            "tool": "script_execute",
            "params": {"script": "print('task')"},
            "target": {"backend_id": "backend-a", "instance_id": "ansa-a",
                       "session_id": "session-a", "generation": 1},
            "model": {"epoch": 1},
            "ttl_seconds": None,
        }

    def create(self, operation_id):
        return self.store.create(
            operation_id, self.request(),
            {"pid": 1234, "process_start": "start", "instance_id": "ansa-a",
             "session_id": "session-a"},
            None,
        )

    def scheduler(self):
        scheduler = object.__new__(TaskScheduler)
        scheduler._lock = threading.RLock()
        scheduler.tasks = self.store
        return scheduler

    def test_terminal_ack_reads_store_and_unknown_still_reconciles(self):
        scheduler = self.scheduler()
        scheduler._sync_task = Mock()
        terminal = self.create("terminal")
        self.store.dispatch(terminal["task_id"])
        self.store.merge({"task_id": terminal["task_id"], "state": "succeeded",
                          "result": {"value": 1}})
        self.store.ack(terminal["task_id"])

        result = scheduler.query_task(terminal["task_id"])
        self.assertEqual(result["state"], "succeeded")
        waited_terminal = scheduler.query_task(terminal["task_id"], wait_ms=10_000)
        self.assertEqual(waited_terminal["state"], "succeeded")
        scheduler._sync_task.assert_not_called()

        unknown = self.create("unknown")
        self.store.dispatch(unknown["task_id"])
        self.store.unknown(unknown["task_id"], "journal unavailable")
        waited = scheduler.query_task(unknown["task_id"], wait_ms=250)
        self.assertEqual(waited["state"], "unknown")
        scheduler._sync_task.assert_not_called()

        reconciled = scheduler.query_task(unknown["task_id"])
        self.assertEqual(reconciled["state"], "unknown")
        scheduler._sync_task.assert_called_once()
        self.assertEqual(scheduler._sync_task.call_args.args[0]["task_id"],
                         unknown["task_id"])

    def test_wait_releases_scheduler_lock_and_wakes_on_ack(self):
        scheduler = self.scheduler()
        scheduler._sync_task = Mock()
        record = self.create("waiting")
        self.store.dispatch(record["task_id"])
        self.store.merge({"task_id": record["task_id"], "state": "running"})
        entered = threading.Event()
        original_wait = self.store.wait_for_query_result

        def mark_wait(task_id, timeout_seconds):
            entered.set()
            return original_wait(task_id, timeout_seconds)

        self.store.wait_for_query_result = mark_wait
        result = []
        errors = []

        def query():
            try:
                result.append(scheduler.query_task(record["task_id"], wait_ms=2_000))
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=query, daemon=True)
        thread.start()
        self.assertTrue(entered.wait(1))
        acquired = scheduler._lock.acquire(timeout=1)
        self.assertTrue(acquired)
        if acquired:
            scheduler._lock.release()

        self.store.merge({"task_id": record["task_id"], "state": "succeeded",
                          "result": {"value": 1}})
        self.store.ack(record["task_id"])
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(result[0]["state"], "succeeded")
        scheduler._sync_task.assert_not_called()

    def test_wait_timeout_returns_snapshot_without_cancelling_or_reconciling(self):
        scheduler = self.scheduler()
        scheduler._sync_task = Mock()
        record = self.create("wait-timeout")
        self.store.dispatch(record["task_id"])
        self.store.merge({"task_id": record["task_id"], "state": "running"})

        started = time.monotonic()
        result = scheduler.query_task(record["task_id"], wait_ms=40)
        self.assertGreaterEqual(time.monotonic() - started, 0.02)
        self.assertEqual(result["state"], "running")
        self.assertEqual(result["dispatch"], "sent")
        self.assertFalse(result["cancel_pending"])
        scheduler._sync_task.assert_not_called()


class TaskHistoryMcpChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.store = TaskStore(Path(self.temp.name) / "state.sqlite3")
        self.addCleanup(self.store.close)

    @staticmethod
    def request(params=None):
        return {
            "tool": "script_execute",
            "params": {"script": "print('task')"} if params is None else params,
            "target": {"backend_id": "backend-a", "instance_id": "ansa-a",
                       "session_id": "session-a", "generation": 1},
            "model": {"epoch": 1},
            "ttl_seconds": None,
        }

    def create(self, operation_id, params=None, *, tool="script_execute"):
        return self.store.create(
            operation_id, dict(self.request(params), tool=tool),
            {"pid": 1234, "process_start": "start", "instance_id": "ansa-a",
             "session_id": "session-a"}, None,
        )

    def make_server(self):
        scheduler = object.__new__(TaskScheduler)
        scheduler._lock = threading.RLock()
        scheduler.tasks = self.store
        service = SimpleNamespace(tasks=self.store, query_task=scheduler.query_task)
        from ansa_mcp_plugin.__main__ import create_server
        return create_server(service), scheduler

    @staticmethod
    def structured(result):
        if isinstance(result, tuple):
            result = result[0]
        return result.structuredContent

    async def test_query_rejection_dual_ids_not_found_failure_and_unknown(self):
        from mcp.server.fastmcp.exceptions import ToolError

        server, scheduler = self.make_server()
        first = self.create("operation-1")
        second = self.create("operation-2")

        rejected = self.structured(await server.call_tool("ansa_task_query", {}))
        self.assertEqual(rejected["error"]["code"], "QUERY_REJECTED")

        found = self.structured(await server.call_tool("ansa_task_query", {
            "task_id": first["task_id"], "operation_id": first["operation_id"],
        }))
        self.assertTrue(found["ok"])
        self.assertEqual(found["task_id"], first["task_id"])
        self.assertIs(type(found["data"]["timing"]["accepted_at_ms"]), int)
        self.assertEqual(found["data"]["timing"]["dispatched_at_ms"], None)
        self.assertEqual(found["data"]["timing"]["completed_at_ms"], None)

        for literal_id in ("null", "true", "123"):
            literal_record = self.create(literal_id)
            literal_result = self.structured(await server.call_tool("ansa_task_query", {
                "operation_id": literal_id,
            }))
            self.assertEqual(literal_result["task_id"], literal_record["task_id"])
        explicit_null = self.structured(await server.call_tool("ansa_task_query", {
            "task_id": None, "operation_id": first["operation_id"],
        }))
        self.assertEqual(explicit_null["task_id"], first["task_id"])

        with self.assertRaises(ToolError):
            await server.call_tool("ansa_task_query", {"task_id": 7})
        with self.assertRaises(ToolError):
            await server.call_tool("ansa_task_query", {"task_id": "x" * 129})

        missing = self.structured(await server.call_tool("ansa_task_query", {"task_id": "missing"}))
        self.assertEqual(missing["error"]["code"], "TASK_NOT_FOUND")
        mismatched = self.structured(await server.call_tool("ansa_task_query", {
            "task_id": first["task_id"], "operation_id": second["operation_id"],
        }))
        self.assertEqual(mismatched["error"]["code"], "TASK_NOT_FOUND")

        class BrokenStore:
            def get(self, **_kwargs):
                raise sqlite3.OperationalError("database read failed")

        scheduler.tasks = BrokenStore()
        unavailable = self.structured(await server.call_tool("ansa_task_query", {"task_id": first["task_id"]}))
        self.assertEqual(unavailable["error"]["code"], "QUERY_UNAVAILABLE")

        scheduler.tasks = self.store
        self.store._db.execute("UPDATE tasks SET state='unknown' WHERE task_id=?", (first["task_id"],))
        unknown = self.structured(await server.call_tool("ansa_task_query", {"task_id": first["task_id"]}))
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(unknown["error"]["code"], "TASK_UNKNOWN")
        self.assertEqual(unknown["recovery"]["action"], "stop_and_verify")
        self.assertNotIn("next_call", unknown["recovery"])
        with self.assertRaises(TaskNotFoundError):
            scheduler.query_task("missing", None)

    async def test_failed_read_and_write_do_not_share_recovery(self):
        server, _ = self.make_server()
        for tool, expected in (("entity_get", "resolve_entities"), ("script_execute", "verify_effects")):
            record = self.create(tool, tool=tool)
            self.store.merge({"task_id": record["task_id"], "state": "failed",
                              "error": "FACE 42 does not exist in deck 1"})
            result = self.structured(await server.call_tool("ansa_task_query", {"operation_id": tool}))
            self.assertEqual(result["recovery"]["action"], expected)
            self.assertFalse(result["recovery"]["replay_allowed"])

    async def test_query_normalizes_signed_zero_in_both_reply_formats(self):
        record = self.create("signed-zero")
        task_id = record["task_id"]
        result = {"faces": [{"unit_normal": [-0.0, 0.0, -1.0], "center": [1e-7, 1.0, 2.0]}]}
        self.store.dispatch(task_id)
        self.store.merge({"task_id": task_id, "state": "succeeded", "result": result})
        self.store.ack(task_id)
        server, _ = self.make_server()

        response = await server.call_tool("ansa_task_query", {"task_id": task_id})

        self.assertFalse(response.isError)
        structured = response.structuredContent
        text = json.loads(response.content[0].text)
        self.assertEqual(text, structured)
        self.assertEqual(structured["task_id"], task_id)
        self.assertEqual(structured["status"], "succeeded")
        for reply in (structured, text):
            face = reply["data"]["result"]["faces"][0]
            self.assertEqual(face["unit_normal"], [0.0, 0.0, -1.0])
            self.assertEqual(math.copysign(1.0, face["unit_normal"][0]), 1.0)
            self.assertEqual(face["center"], [1e-7, 1.0, 2.0])
        stored_normal = self.store.get(task_id=task_id)["result"]["faces"][0]["unit_normal"]
        self.assertEqual(math.copysign(1.0, stored_normal[0]), -1.0)

    async def test_query_wait_is_strict_and_zero_keeps_legacy_call(self):
        from mcp.server.fastmcp.exceptions import ToolError

        record = self.create("operation-wait")
        query = Mock(return_value=record)
        service = SimpleNamespace(tasks=self.store, query_task=query)
        from ansa_mcp_plugin.__main__ import create_server
        server = create_server(service)

        zero = self.structured(await server.call_tool("ansa_task_query", {
            "task_id": record["task_id"],
        }))
        self.assertEqual(zero["status"], "queued")
        query.assert_called_once_with(record["task_id"], None)

        query.reset_mock()
        bounded = self.structured(await server.call_tool("ansa_task_query", {
            "task_id": record["task_id"], "wait_ms": 250,
        }))
        self.assertEqual(bounded["status"], "queued")
        query.assert_called_once_with(record["task_id"], None, 250)

        for wait_ms in (True, -1, 10_001, 1.5, "1"):
            with self.subTest(wait_ms=wait_ms), self.assertRaises(ToolError):
                await server.call_tool("ansa_task_query", {
                    "task_id": record["task_id"], "wait_ms": wait_ms,
                })

    async def test_batch_reads_validate_before_admission_and_keep_partial_receipts(self):
        from mcp.server.fastmcp.exceptions import ToolError
        from ansa_mcp_plugin.__main__ import create_server

        record = self.create("summary")
        submit = Mock(side_effect=[record, RuntimeError("stale model")])
        query = Mock(return_value=dict(record, state="succeeded", result={"entity_count": 42}))
        server = create_server(SimpleNamespace(submit_task=submit, query_task=query),
                               tool_profile="geometry", short_read_wait_ms=500)
        args = dict(expected_target=record["task"]["target"], expected_model={"epoch": 1}, deck=1)
        first = {"tool": "model_summary", "operation_id": "summary"}
        for invalid in [first, {"tool": "entity_delete", "operation_id": "unsafe"}]:
            with self.assertRaises(ToolError):
                await server.call_tool("ansa_read_batch", dict(args, reads=[first, invalid]))
        submit.assert_not_called()

        reads = [first, {"tool": "entity_list", "operation_id": "faces", "entity_type": "FACE"},
                 {"tool": "entity_find", "operation_id": "parts", "pattern": "Bracket"}]
        result = self.structured(await server.call_tool("ansa_read_batch", dict(args, reads=reads)))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"]["code"], "BATCH_PARTIAL")
        items = result["data"]["items"]
        self.assertEqual([i["status"] for i in items], ["succeeded", "failed", "not_submitted"])
        self.assertEqual(items[0]["task_id"], record["task_id"])
        self.assertEqual(items[0]["data"]["result"]["entity_count"], 42)
        self.assertEqual(items[1]["error"]["code"], "TASK_REJECTED")
        self.assertEqual(items[1]["recovery"]["action"], "check_preconditions")
        self.assertEqual(submit.call_count, 2)
        self.assertEqual(submit.call_args.args[1], {"deck": 1, "entity_type": "FACE",
                                                   "fields": None, "offset": 0, "limit": 100})

    async def test_short_read_wait_error_keeps_admitted_task_receipt(self):
        from ansa_mcp_plugin.__main__ import create_server

        record = self.create("short-read")
        args = {
            "operation_id": record["operation_id"],
            "expected_target": record["task"]["target"],
            "expected_model": record["task"]["model"],
        }
        submit = Mock(return_value=record)
        query = Mock(side_effect=OSError("backend disconnected after admission"))
        service = SimpleNamespace(submit_task=submit, query_task=query)
        server = create_server(service, short_read_wait_ms=75)

        reply = self.structured(await server.call_tool("ansa_model_summary", args))

        self.assertTrue(reply["ok"])
        self.assertEqual(reply["status"], "queued")
        self.assertEqual(reply["recovery"]["next_call"]["arguments"],
                         {"task_id": record["task_id"], "wait_ms": 3000})
        self.assertEqual(reply["task_id"], record["task_id"])
        self.assertEqual(reply["operation_id"], record["operation_id"])
        self.assertTrue(reply["warnings"])
        submit.assert_called_once_with("model_summary", {}, record["operation_id"],
                                       args["expected_target"], args["expected_model"], 300)
        query.assert_called_once_with(record["task_id"], record["operation_id"], 75)

    async def test_short_read_returns_receipt_when_query_transport_stalls(self):
        import asyncio
        from ansa_mcp_plugin.__main__ import create_server

        record = self.create("slow-query")
        release = threading.Event()

        def query(*_args):
            release.wait(5)
            return record

        service = SimpleNamespace(submit_task=Mock(return_value=record), query_task=Mock(side_effect=query))
        server = create_server(service, short_read_wait_ms=50)
        try:
            result = await asyncio.wait_for(server.call_tool("ansa_model_summary", {
                "operation_id": record["operation_id"],
                "expected_target": record["task"]["target"],
                "expected_model": record["task"]["model"],
            }), timeout=1)
        finally:
            release.set()
        self.assertEqual(self.structured(result)["task_id"], record["task_id"])
        self.assertEqual(self.structured(result)["status"], "queued")
        service.query_task.assert_called_once_with(record["task_id"], record["operation_id"], 50)

    async def test_task_list_filters_shape_privacy_strict_schema_and_tool_count(self):
        from mcp.server.fastmcp.exceptions import ToolError

        server, _scheduler = self.make_server()
        record = self.create("operation-secret", {
            "script": "SECRET_SCRIPT_BODY", "params": "SECRET_REQUEST_BODY",
        })
        self.store._db.execute(
            "UPDATE tasks SET result_json=?,error_json=? WHERE task_id=?",
            (json.dumps("SECRET_RESULT_BODY"), json.dumps("SECRET_ERROR_BODY"), record["task_id"]),
        )

        tools = await server.list_tools()
        for name in ("ansa_task_list", "ansa_task_query"):
            tool = next(item for item in tools if item.name == name)
            self.assertIs(tool.inputSchema.get("additionalProperties"), False)
        list_schema = next(item for item in tools if item.name == "ansa_task_list").inputSchema
        self.assertTrue({"limit", "state", "before_sequence"}.issubset(list_schema["properties"]))
        query_schema = next(item for item in tools if item.name == "ansa_task_query").inputSchema
        self.assertEqual(
            {key: query_schema["properties"]["wait_ms"][key]
             for key in ("type", "minimum", "maximum")},
            {"type": "integer", "minimum": 0, "maximum": 10_000},
        )
        self.assertEqual(query_schema["properties"]["wait_ms"]["default"], 0)
        self.assertNotIn("wait_ms", query_schema.get("required", []))

        response = self.structured(await server.call_tool("ansa_task_list", {
            "limit": 10, "state": "queued", "before_sequence": 2**63 - 1,
        }))
        data = response["data"]
        self.assertEqual(set(data), {
            "tasks", "limit", "state", "before_sequence", "has_more", "next_before_sequence",
        })
        self.assertEqual((data["limit"], data["state"], data["before_sequence"]), (10, "queued", 2**63 - 1))
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(set(data["tasks"][0]), {
            "task_id", "operation_id", "state", "tool", "dispatch", "cancel_pending", "target", "model",
        })
        serialized = json.dumps(data, ensure_ascii=False)
        for secret in ("SECRET_SCRIPT_BODY", "SECRET_REQUEST_BODY", "SECRET_RESULT_BODY", "SECRET_ERROR_BODY"):
            self.assertNotIn(secret, serialized)

        nullable = self.structured(await server.call_tool("ansa_task_list", {
            "limit": 10, "state": None, "before_sequence": None,
        }))
        self.assertEqual(nullable["data"]["tasks"], data["tasks"])
        self.assertIsNone(nullable["data"]["state"])
        self.assertIsNone(nullable["data"]["before_sequence"])

        for name, args in (
            ("ansa_task_list", {"unexpected": 1}),
            ("ansa_task_list", {"limit": True}),
            ("ansa_task_list", {"state": 1}),
            ("ansa_task_list", {"before_sequence": True}),
            ("ansa_task_list", {"before_sequence": "null"}),
            ("ansa_task_list", {"state": "null"}),
            ("ansa_task_query", {"unexpected": 1}),
            ("ansa_task_query", {"task_id": "missing", "wait_ms": 10_001}),
        ):
            with self.subTest(name=name, args=args), self.assertRaises(ToolError):
                await server.call_tool(name, args)
