"""Durable FIFO dispatch and evidence-based reconciliation, never write replay."""

import json
import threading
import sqlite3
import time

from .tasks import TaskStore, historical_unknown, task_query_wait_complete, task_result_persisted
from .hex_workflow import HexWorkflow
from ansa_mcp_shared.operations import (
    TASK_TOOLS, model_write_allowed, validate_surface_mesh_request, writes_model,
)

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "expired"})
TOOLS = TASK_TOOLS


class ContextMismatchError(RuntimeError):
    """Authoritative evidence that the immutable target/model context is stale."""


class TaskNotFoundError(LookupError):
    """The requested durable task record does not exist."""


def validate_wait_ms(value):
    if type(value) is not int or not 0 <= value <= 10_000:
        raise ValueError("wait_ms must be an integer between 0 and 10000")


class TaskScheduler:
    def start_scheduler(self):
        self.tasks = TaskStore(self.runtime_home / "state.sqlite3")
        self._hex_workflows = {}
        self.dispatch_blocked = False
        self._stop_scheduler = threading.Event()
        self._scheduler = threading.Thread(target=self._schedule_loop, name="ansa-mcp-scheduler", daemon=True)
        self._scheduler.start()

    def submit_task(self, tool, params, operation_id, expected_target, expected_model, ttl_seconds=300):
        request = {"tool": tool, "params": params, "target": expected_target,
                   "model": expected_model, "ttl_seconds": ttl_seconds}
        with self._lock:
            existing = self.tasks.lookup(operation_id, request)
            if existing is not None:
                return existing  # Idempotency precedes current context checks.
            if self.closed or self.dispatch_blocked:
                raise RuntimeError("Backend admission is stopped")
            if tool not in TOOLS:
                raise ValueError("Unsupported controlled operation")
            validate_surface_mesh_request(tool, params)
            snapshot = self.model_snapshot(expected_target)
            if snapshot.get("exit_pending"):
                raise RuntimeError("Native exit pending; query the launch status")
            busy = self.tasks.busy(*self._hex_key(expected_target))
            if (tool == "instance_exit" and busy) or any(r["task"]["tool"] == "instance_exit" for r in busy):
                raise RuntimeError("Reconcile all original tasks before requesting exit")
            if snapshot.get("stopped"):
                raise RuntimeError("The ANSA panel has stopped task admission")
            if snapshot.get("persistence_blocked"):
                raise RuntimeError("Executor persistence failed; new task admission is stopped")
            if expected_model != {"epoch": snapshot["model"]["epoch"]}:
                raise RuntimeError("Model context is missing or stale")
            if writes_model(tool) and not model_write_allowed(snapshot["model"], tool):
                raise RuntimeError("Model replacement guard is unavailable; writes are closed")
            workflow = self._hex_workflow(expected_target)
            if workflow is not None:
                workflow.reconcile_restore(self.tasks, expected_model)
                if workflow.guards(tool):
                    self._require_idle_hex_writes(expected_target)
                workflow.check(self.tasks, tool, params, expected_target, expected_model)
            identity = {k: snapshot[k] for k in ("pid", "process_start", "instance_id", "session_id")}
            try:
                record = self.tasks.create(operation_id, request, identity, ttl_seconds)
                if workflow is not None:
                    workflow.admitted(record)
                return record
            except sqlite3.Error:
                self.dispatch_blocked = True
                raise

    @staticmethod
    def _hex_key(target):
        return target["instance_id"], target["session_id"]

    def _hex_workflow(self, target):
        workflows = getattr(self, "_hex_workflows", None)
        if workflows is None:
            return None
        key = self._hex_key(target)
        if key in workflows:
            return workflows[key]
        if self.store.hex_workflow_enabled(key):
            return workflows.setdefault(key, HexWorkflow(target, int(time.time() * 1000)))
        return None

    def _require_idle_hex_writes(self, target):
        if any(writes_model(record["task"]["tool"])
               for record in self.tasks.busy(*self._hex_key(target))):
            raise ValueError("Reconcile the original model write before proceeding with hex workflow")

    def hex_workflow(self, action, target, model, review=None):
        with self._lock:
            snapshot = self.model_snapshot(target)
            if {"epoch": snapshot["model"]["epoch"]} != model:
                raise ValueError("Hex workflow model context is stale")
            workflow = self._hex_workflow(target)
            if action == "status":
                if not workflow:
                    return {"protected": False, "state": "inactive"}
                result = workflow.status(self.tasks, model, target)
                if result["state"] == "pending":
                    connection = self.connections.get(target["instance_id"])
                    result["review_delivered"] = (
                        connection is not None and not getattr(connection, "closed", False)
                        and getattr(connection, "panel_review_id", None) == result["review_id"]
                    )
                return result
            if self.closed or self.dispatch_blocked or snapshot.get("stopped") or snapshot.get("persistence_blocked"):
                raise ValueError("The current binding is not available for a hex workflow review")
            self._require_idle_hex_writes(target)
            if action == "begin":
                if workflow is None:
                    workflow = HexWorkflow(target, int(time.time() * 1000))
                    self.store.set_hex_workflow(self._hex_key(target), True)
                    self._hex_workflows[self._hex_key(target)] = workflow
                return workflow.status(self.tasks, model, target)
            if action != "propose" or workflow is None or not isinstance(review, dict):
                raise ValueError("Begin the protected hex workflow before proposing a review")
            return workflow.propose(self.tasks, target, model, dict(review))

    def _panel_hex_review(self, connection, review_id):
        with self._lock:
            registered = connection.registration
            current = self.store.current()
            if (not current or current["state"] != "active"
                    or self.connections.get(registered["instance_id"]) is not connection
                    or any(current[k] != registered[k] for k in ("instance_id", "session_id", "pid", "process_start"))):
                raise ValueError("Review was not confirmed by the current bound panel")
            target = {key: current[key] for key in ("backend_id", "instance_id", "session_id", "generation")}
            workflow = self._hex_workflow(target)
            if not workflow or workflow.target != target:
                raise ValueError("The review belongs to a different binding")
            snapshot = self.model_snapshot(target)
            if self.closed or self.dispatch_blocked or snapshot.get("stopped") or snapshot.get("persistence_blocked"):
                raise ValueError("The current binding is not available for a hex workflow review")
            self._require_idle_hex_writes(target)
            pending = workflow.pending
            if pending and pending["review_id"] == review_id and pending["phase"] != "finish":
                workflow.check_files(pending)
            if workflow.approve(review_id, {"epoch": snapshot["model"]["epoch"]}):
                self.store.set_hex_workflow(self._hex_key(target), False)
                self._hex_workflows.pop(self._hex_key(target))

    def query_task(self, task_id=None, operation_id=None, wait_ms=0):
        """Read a task and optionally wait for scheduler-driven persisted progress."""
        validate_wait_ms(wait_ms)
        deadline = time.monotonic() + (wait_ms / 1000.0)
        record = self.tasks.get(task_id=task_id, operation_id=operation_id)
        if record is None:
            raise TaskNotFoundError("Task or operation was not found")

        if task_result_persisted(record):
            return record
        if wait_ms > 0 and record["state"] == "unknown":
            return record

        if wait_ms == 0:
            if record["dispatch"] == "sent":
                with self._lock:
                    record = self.tasks.get(task_id=record["task_id"])
                    if record is None:
                        raise TaskNotFoundError("Task or operation was not found")
                    if record["dispatch"] == "sent" and not task_result_persisted(record):
                        self._sync_task(record)
                record = self.tasks.get(task_id=record["task_id"])
                if record is None:
                    raise TaskNotFoundError("Task or operation was not found")
            return record

        if task_query_wait_complete(record):
            return record
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return record
        record = self.tasks.wait_for_query_result(record["task_id"], remaining)
        if record is None:
            raise TaskNotFoundError("Task or operation was not found")
        return record

    def cancel_task(self, task_id):
        with self._lock:
            record = self.tasks.cancel(task_id)
            if record is None:
                raise LookupError("Task was not found")
            if record["cancel_pending"]:
                self._sync_task(record)
            return self.tasks.get(task_id=task_id)

    def _task_connection(self, task):
        identity = task["identity"]
        registration = next((r for r in self.discover() if all(r[k] == identity[k] for k in identity)), None)
        if registration is None:
            raise ConnectionError("Original executor session is unavailable; result remains unknown")
        return self._connect(registration)

    def _merge_record(self, record, received):
        if received is None:
            return None
        if received.get("task") != record["task"] or received.get("task_id") != record["task_id"]:
            raise RuntimeError("Executor result has a different immutable task identity")
        return self.tasks.merge(received)

    def _sync_task(self, record):
        if historical_unknown(record):
            return
        try:
            connection = self._task_connection(record["task"])
            received = connection.call("task_query", task_id=record["task_id"])
            if received and received.get("journal_blocked") and received["state"] == "running":
                self.tasks.unknown(record["task_id"], "Executor persistence failed after claim; operation may have executed")
                return
            current = self.store.current()
            original = record["task"]["target"]
            same_grant = bool(current and current["state"] == "active" and all(
                original[k] == current[k] for k in original) and original["backend_id"] == self.backend_id)
            needs_cancel = record["cancel_pending"] or not same_grant or received is None
            if needs_cancel and (received is None or received["state"] == "queued"):
                received = connection.call("task_cancel", task=record["task"],
                                           state="cancelled" if record["cancel_pending"] else "expired")
            merged = self._merge_record(record, received)
            if merged and merged["state"] in TERMINAL and not merged["acked"]:
                # The local COMMIT above must precede the executor ACK.
                acknowledged = connection.call("result_ack", task_id=record["task_id"])
                if acknowledged and acknowledged.get("acked") is True:
                    self.tasks.ack(record["task_id"])
        except (OSError, RuntimeError, ValueError, LookupError) as exc:
            self.tasks.unknown(record["task_id"], str(exc))

    def _reconcile_target(self, instance_id, session_id):
        for record in self.tasks.busy(instance_id, session_id):
            if record["dispatch"] == "sent":
                self._sync_task(record)
            elif record["task"]["target"]["backend_id"] != self.backend_id:
                self.tasks.merge({"task_id": record["task_id"], "state": "expired",
                                  "error": "Backend identity changed before dispatch"})

    def _schedule_loop(self):
        while not self._stop_scheduler.wait(0.2):
            try:
                with self._lock:
                    if self.closed or self.dispatch_blocked:
                        continue
                    self.tasks.expire()
                    for record in self.tasks.pending():
                        if record["dispatch"] == "sent":
                            self._sync_task(record)
                        elif record["task"]["target"]["backend_id"] != self.backend_id:
                            self.tasks.merge({"task_id": record["task_id"], "state": "expired",
                                              "error": "Backend restarted before dispatch"})
                    current = self.store.current()
                    if not current or current["state"] != "active" or current["backend_id"] != self.backend_id:
                        continue
                    busy = self.tasks.busy(current["instance_id"], current["session_id"])
                    if any(r["dispatch"] == "sent" for r in busy):
                        continue
                    record = self.tasks.next_queued()
                    if record is None:
                        continue
                    task = record["task"]
                    try:
                        snapshot = self.model_snapshot(task["target"])
                        if snapshot.get("exit_pending") or snapshot.get("stopped"):
                            continue
                        if snapshot.get("persistence_blocked"):
                            continue
                        if task["model"] != {"epoch": snapshot["model"]["epoch"]}:
                            raise ContextMismatchError("Model replaced before dispatch")
                    except ContextMismatchError as exc:
                        self.tasks.merge({"task_id": record["task_id"], "state": "expired", "error": str(exc)})
                        continue
                    except (RuntimeError, OSError, ValueError) as exc:
                        self.last_error = "Waiting for authoritative main-thread context: " + str(exc)
                        continue
                    workflow = self._hex_workflow(task["target"])
                    if workflow and workflow.guards(task["tool"]):
                        try:
                            if workflow.last_write != record["task_id"] or not workflow.approved:
                                raise ValueError("The protected write has no current review")
                            workflow.check_files(workflow.approved)
                        except (OSError, ValueError) as exc:
                            self.tasks.merge({"task_id": record["task_id"], "state": "expired", "error": str(exc)})
                            continue
                    record = self.tasks.dispatch(record["task_id"])
                    if record["state"] != "queued":
                        continue
                    try:
                        received = self._task_connection(task).call("task_submit", task=task)
                        self._merge_record(record, received)
                    except (RuntimeError, OSError, ValueError) as exc:
                        self.tasks.unknown(record["task_id"], str(exc))
            except Exception as exc:
                # Durable state failure disables both new admission and dispatch.
                self.dispatch_blocked = True
                self.last_error = "Task persistence or scheduling failed: " + str(exc)
            finally:
                try:
                    with self._lock:
                        if not self.closed:
                            self._notify_panels()
                except Exception as exc:
                    self.dispatch_blocked = True
                    self.last_error = "Panel state persistence or notification failed: " + str(exc)
