"""Backend lifecycle, discovery, explicit binding and durable local services."""

import json
import os
from pathlib import Path
import secrets
import threading
import time
import uuid

from ansa_mcp_shared.identity import same_process_alive
from ansa_mcp_shared import COMPONENT_REVISION

from .connection import BridgeConnection
from .panel_tasks import panel_task, locate_params
from .instances import launch, launch_status, selection_key
from .lock import BackendLock
from .security import ensure_private_directory, ensure_safe_parent, verify_private_path
from .store import BindingStore
from .tasks import executor_exited, historical_unknown
from .memory import MemoryStore
from .log_reader import TaskLogReader
from .scheduler import TaskScheduler, ContextMismatchError


_CONNECTION_TIMEOUT = 2.0
_AUTHENTICATION_TIMEOUT = 5.0
_RECONNECT_MAX_SECONDS = 15.0


class Service(TaskScheduler):
    def __init__(self, runtime_home):
        ensure_safe_parent(runtime_home)
        self.runtime_home = Path(runtime_home).resolve()
        ensure_private_directory(self.runtime_home)
        for name in ("config", "instances", "launches"):
            ensure_private_directory(self.runtime_home / name)
        for name in ("config/token.txt", "state.sqlite3", "state.sqlite3-wal", "state.sqlite3-shm", "backend.lock"):
            path = self.runtime_home / name
            if path.exists():
                verify_private_path(path)
        self.lock = BackendLock(self.runtime_home / "backend.lock")
        try:
            self.backend_id = str(uuid.uuid4())
            token_file = self.runtime_home / "config" / "token.txt"
            if not token_file.exists():
                with token_file.open("x", encoding="ascii") as stream:
                    stream.write(secrets.token_hex(32))
            verify_private_path(token_file)
            self.token = token_file.read_text(encoding="ascii").strip()
            if len(self.token) != 64 or any(c not in "0123456789abcdef" for c in self.token):
                raise RuntimeError("Invalid runtime token")
            self.store = BindingStore(self.runtime_home / "state.sqlite3")
            try:
                self.memory = MemoryStore(self.runtime_home / "state.sqlite3")
            except Exception:
                self.store.close()
                raise
        except Exception:
            self.lock.close()
            raise
        self.connections = {}
        self._connecting = set()
        self._connection_diagnostics = {}
        self._lock = threading.RLock()
        self.last_error = None
        self.closed = False
        try:
            self.start_scheduler()
            self.log_reader = TaskLogReader(self.runtime_home, self.tasks)
            self._discovery = threading.Thread(target=self._discover_loop, name="ansa-mcp-discovery", daemon=True)
            self._discovery.start()
        except Exception:
            with self._lock:
                self.closed = True
                stop = getattr(self, "_stop_scheduler", None)
                if stop is not None:
                    stop.set()
                for connection in self.connections.values():
                    connection.close()
                self.connections.clear()
            scheduler = getattr(self, "_scheduler", None)
            if scheduler is not None and scheduler.ident is not None:
                scheduler.join(timeout=10)
            tasks = getattr(self, "tasks", None)
            if tasks is not None:
                tasks.close()
            self.memory.close()
            self.store.close()
            self.lock.close()
            raise

    def discover(self):
        registrations = []
        for path in (self.runtime_home / "instances").glob("*/connection.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if any(key not in data for key in ("version", "host", "port", "pid", "process_start", "instance_id", "session_id")):
                    continue
                if data["version"] != 1 or not isinstance(data["session_id"], str) or not data["session_id"]:
                    continue
                if data.get("host") != "127.0.0.1" or data.get("instance_id") != path.parent.name:
                    continue
                # Windows can retain creation times for exited processes while handles remain open.
                if not (1 <= data["port"] <= 65535) or not same_process_alive(data["pid"], data["process_start"]):
                    continue
                registrations.append(data)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return registrations

    def _discover_loop(self):
        """Connect outside the scheduler lock; auto-select only an unambiguous interactive GUI."""
        while not self._stop_scheduler.wait(.5):
            registrations = self.discover()
            self._prune_connection_state(registrations)
            for registration in registrations:
                try:
                    self._connect(registration)
                except Exception:
                    # _connect records actual failures; in-progress connections
                    # and backoff are not new failures and must not extend it.
                    if self.closed:
                        return

            if len(registrations) == 1 and registrations[0].get("purpose") == "interactive":
                try:
                    self._auto_select(registrations[0])
                except (LookupError, OSError, RuntimeError, ValueError) as exc:
                    self.last_error = str(exc)

    def _automatic_handoff_allowed(self, current):
        if current is not None and not executor_exited(current):
            return False
        return all(historical_unknown(record) for record in self.tasks.pending())

    def _auto_select(self, registration):
        if os.environ.get("ANSA_MCP_AUTO_SELECT", "1") != "1":
            return
        with self._lock:
            if self.closed or self.dispatch_blocked or not self._automatic_handoff_allowed(self.store.current()):
                return
            if self.discover() != [registration]:
                return
            self.bind(registration["instance_id"], automatic=True)
            self.last_error = None

    def target_select(self, instance_id, selection_token):
        with self._lock:
            status = self.status()
            if status["recovery_required"] and not status["previous_target_exited"]:
                raise ValueError("Recover the previous binding from the native panel before switching")
            if self.dispatch_blocked or status["selection_token"] != selection_token:
                raise ValueError("Selection expired or blocked; list ANSA instances again")
            if not status["active_target"] and status["tasks"]:
                raise ValueError("Reconcile original tasks before selecting a new instance")
            candidate = next((row for row in status["instances"] if row["instance_id"] == instance_id), None)
            if not candidate or not candidate.get("selectable"):
                raise ValueError("Choose a ready interactive single-model instance")
            if (status["active_target"] or {}).get("instance_id") == instance_id:
                return status
            self.bind(instance_id, selection=candidate)
            self.last_error = None
            return self.status()

    def instance_launch(self, operation_id, query_only):
        with self._lock:
            if not query_only:
                if self.closed or self.dispatch_blocked:
                    raise RuntimeError("Backend unavailable for launch")
                launch(self.runtime_home, operation_id)
            return launch_status(self.runtime_home, operation_id, self.status()["instances"])

    def _connect(self, registration):
        instance_id = registration["instance_id"]
        with self._lock:
            if self.closed:
                raise RuntimeError("Backend is stopping")
            existing = self.connections.get(instance_id)
            if existing and not existing.closed and existing.registration == registration:
                return existing
            if instance_id in self._connecting:
                raise ConnectionError("ANSA bridge connection is being established")
            if existing:
                self.connections.pop(instance_id, None)
                if existing.closed and existing.failure_reason:
                    self._record_connection_failure(
                        registration, existing.failure_stage or "reader", existing.failure_reason
                    )
                existing.close()
            remaining = self._connection_retry_remaining(registration)
            if remaining > 0:
                diagnostic = self._connection_diagnostics[instance_id]
                raise ConnectionError(
                    f"ANSA bridge reconnect is delayed for {remaining:.1f}s: {diagnostic['failure_reason']}"
                )
            self._connecting.add(instance_id)
        connection = None
        try:
            connection = BridgeConnection(
                registration, self.token, self._panel_bind, backend_id=self.backend_id,
                connect_timeout=_CONNECTION_TIMEOUT, auth_timeout=_AUTHENTICATION_TIMEOUT, start_reader=False,
            )
            connection.on_panel_action = self._panel_action
            connection.on_hex_review = self._receive_hex_review
            with self._lock:
                if self.closed:
                    raise RuntimeError("Backend is stopping")
                self.connections[instance_id] = connection
                connection.start_reader()
                self._clear_connection_failure(instance_id)
            return connection
        except Exception as exc:
            if connection is not None:
                connection.close()
                with self._lock:
                    if self.connections.get(instance_id) is connection:
                        self.connections.pop(instance_id, None)
            self._record_connection_failure(registration, getattr(exc, "connection_stage", "connect"), exc)
            raise
        finally:
            with self._lock:
                self._connecting.discard(instance_id)

    @staticmethod
    def _registration_identity(registration):
        return tuple(registration.get(key) for key in ("pid", "process_start", "session_id", "port"))

    @staticmethod
    def _retry_delay(failure_count):
        exponent = min(max(failure_count - 1, 0), 4)
        return min(float(2 ** exponent), _RECONNECT_MAX_SECONDS)

    @staticmethod
    def _failure_reason(reason):
        if isinstance(reason, BaseException):
            return str(reason).strip() or type(reason).__name__
        return str(reason).strip() or "Unknown connection failure"

    def _record_connection_failure(self, registration, stage, reason):
        instance_id = registration["instance_id"]
        identity = self._registration_identity(registration)
        with self._lock:
            previous = self._connection_diagnostics.get(instance_id)
            count = previous["failure_count"] + 1 if previous and previous["registration"] == identity else 1
            delay = self._retry_delay(count)
            self._connection_diagnostics[instance_id] = {
                "registration": identity,
                "failure_stage": stage or "connect",
                "failure_reason": self._failure_reason(reason),
                "failure_count": count,
                "retry_at": time.monotonic() + delay,
            }

    def _clear_connection_failure(self, instance_id):
        with self._lock:
            self._connection_diagnostics.pop(instance_id, None)

    def _connection_retry_remaining(self, registration):
        instance_id = registration["instance_id"]
        with self._lock:
            diagnostic = self._connection_diagnostics.get(instance_id)
            if not diagnostic or diagnostic["registration"] != self._registration_identity(registration):
                return 0.0
            return max(0.0, diagnostic["retry_at"] - time.monotonic())

    def _connection_diagnostics_snapshot(self):
        now = time.monotonic()
        with self._lock:
            return {
                instance_id: {
                    "failure_stage": diagnostic["failure_stage"],
                    "failure_reason": diagnostic["failure_reason"],
                    "failure_count": diagnostic["failure_count"],
                    "retry_in_seconds": round(max(0.0, diagnostic["retry_at"] - now), 3),
                }
                for instance_id, diagnostic in sorted(self._connection_diagnostics.items())
            }

    def _prune_connection_state(self, registrations):
        active = {item["instance_id"]: self._registration_identity(item) for item in registrations}
        with self._lock:
            for instance_id, connection in list(self.connections.items()):
                if active.get(instance_id) == self._registration_identity(connection.registration):
                    continue
                self.connections.pop(instance_id, None)
                try:
                    connection.close()
                except Exception:
                    pass
            for instance_id, diagnostic in list(self._connection_diagnostics.items()):
                if active.get(instance_id) != diagnostic["registration"]:
                    self._connection_diagnostics.pop(instance_id, None)

    def _panel_bind(self, instance_id):
        try:
            self.bind(instance_id)
            self.last_error = None
            self._notify_panels()
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)
                if not self.closed:
                    self.store.audit_failure(instance_id, str(exc))
                    self._notify_panels()

    def _panel_action(self, connection, action, task_id):
        # Only accept a reference. Rebuild the entire request from the durable report.
        with self._lock:
            current = self.store.current()
            instance = connection.registration["instance_id"]
            if (self.closed or self.connections.get(instance) is not connection or not current
                    or current["state"] != "active" or current["backend_id"] != self.backend_id
                    or any(current[k] != connection.registration[k]
                           for k in ("instance_id", "session_id", "pid", "process_start"))):
                return
            target = {k: current[k] for k in ("backend_id", "generation", "instance_id", "session_id")}
            try:
                row = self.tasks.get(task_id=task_id)
                if not row or row["task"]["target"] != target:
                    raise ValueError("任务不属于此绑定")
                if action == "query":
                    state = self.query_task(task_id=task_id)["state"]
                    message = "原任务状态 · " + state
                elif action == "locate":
                    params = locate_params(row)
                    if not params or self.tasks.busy(instance, current["session_id"]):
                        raise ValueError("报告不可定位或有未决操作")
                    tool = "panel_scope_locate" if row["task"]["tool"] == "mesh_scope_read" else "quality_locate"
                    self.submit_task(tool, params, "panel-locate-" + task_id,
                                     target, row["task"]["model"])
                    message = "定位请求已受理，请核对定位结果"
                else:
                    return
            except Exception:
                message = "请求未确认，请核对原任务、绑定和报告范围"
            connection.panel_feedback = (task_id, message)
            self._notify_panels()

    def _notify_panels(self):
        current = self.store.current()
        active = current if current and current["state"] == "active" and current["backend_id"] == self.backend_id else None
        try:
            tasks = [panel_task(r) for r in self.tasks.recent(30)]
        except Exception as exc:
            self.dispatch_blocked = True
            self.last_error = "Panel task history persistence failed: " + str(exc)
            tasks = []
        cached = getattr(self, "_panel_model", None)
        model = cached[1] if active and cached and cached[0] == active["instance_id"] else None
        snapshot = getattr(self, "_panel_snapshot", None)
        if active and snapshot and all(snapshot.get(key) == active[key] for key in ("pid", "instance_id", "session_id")):
            expected_auth = {"backend_id": self.backend_id, "generation": active["generation"], "active": True}
            if snapshot.get("authorization") == expected_auth:
                active = {**active, "model": snapshot["model"], "version": snapshot.get("version"),
                          "deck": snapshot.get("deck"), "deck_name": snapshot.get("deck_name"),
                          "authorization": expected_auth, "model_snapshot_cached": True}
        value = {"active_target": active, "active_model": model, "tasks": tasks,
                 "backend_revision": COMPONENT_REVISION,
                 "dispatch_blocked": self.dispatch_blocked, "error": self.last_error}
        if active:
            workflow = self._hex_workflow(active)
            if workflow and workflow.pending and model:
                target = {k: active[k] for k in ("backend_id", "generation", "instance_id", "session_id")}
                review = workflow.status(self.tasks, {"epoch": model["epoch"]}, target)
                if review["state"] == "pending":
                    if workflow.pending.get("review_image"):
                        review.update({key: workflow.pending[key] for key in
                                       ("review_image", "review_image_sha256")})
                    value["hex_review"] = review
                else:
                    value["hex_review_stale"] = review["reason"]
        for instance_id, connection in list(self.connections.items()):
            panel = {**value, "tasks": [r for r in tasks if r["target"]["instance_id"] == instance_id]}
            feedback = getattr(connection, "panel_feedback", None)
            if isinstance(feedback, tuple):
                panel["panel_feedback"] = feedback
            if not active or instance_id != active["instance_id"]:
                panel.pop("hex_review", None)
                panel.pop("hex_review_stale", None)
            signature = json.dumps(panel, sort_keys=True, allow_nan=False)
            if getattr(connection, "panel_state_signature", None) == signature:
                continue
            try:
                if connection.call("backend_status", state=panel) is not True:
                    continue
                connection.panel_review_id = panel.get("hex_review", {}).get("review_id")
                connection.panel_state_signature = signature
            except (OSError, RuntimeError):
                pass

    def _receive_hex_review(self, connection, review_id):
        try:
            self._panel_hex_review(connection, review_id)
            self.last_error = None
        except (OSError, RuntimeError, ValueError, LookupError) as exc:
            self.last_error = str(exc)

    def bind(self, instance_id, *, automatic=False, selection=None):
        """All selection paths share live identity and authorization checks."""
        with self._lock:
            if self.closed:
                raise RuntimeError("Backend is stopping")
            registrations = {item["instance_id"]: item for item in self.discover()}
            if instance_id not in registrations:
                raise LookupError("Panel target is not a live registered process")
            candidate = self._connect(registrations[instance_id])
            snapshot = candidate.call("probe")
            self._check_identity(snapshot, registrations[instance_id])
            current = self.store.current()
            if automatic or selection is not None:
                if (registrations[instance_id].get("purpose") != "interactive"
                        or snapshot.get("model_counts") != [1] or snapshot.get("multiple_models_seen")
                        or snapshot.get("stopped") or snapshot.get("persistence_blocked")):
                    raise ValueError("ANSA instance is not eligible for interactive selection")
                if automatic and (len(registrations) != 1 or not self._automatic_handoff_allowed(current)):
                    raise ValueError("Window selection is ambiguous")
                if selection and (any(snapshot[k] != selection[k] for k in
                                      ("session_id", "process_start", "pid", "instance_id"))
                                  or snapshot["model"]["epoch"] != selection["model"]["epoch"]):
                    raise ValueError("Window or model changed during selection")
            if current:
                self._reconcile_target(current["instance_id"], current["session_id"])
                busy = self.tasks.busy(current["instance_id"], current["session_id"])
                alive = same_process_alive(current.get("pid"), current.get("process_start"))
                if busy and alive:
                    raise RuntimeError("Old target has queued, running or unknown tasks; finish or confirm cancellation before switching")
            candidate_tasks = candidate.call("task_status")
            if candidate_tasks["busy"] or candidate_tasks["blocked"]:
                raise RuntimeError("Candidate executor requires task recovery before binding")
            for registration in registrations.values():
                actual = self._connect(registration).call("authorization")
                if actual and actual.get("active"):
                    if not current or registration["instance_id"] != current["instance_id"] or (actual.get("backend_id"), actual.get("generation")) != (current["backend_id"], current["generation"]):
                        raise RuntimeError("Unaccounted residual execution grant; explicit recovery required")
            old_connection = None
            if current and current["state"] in ("intent", "active"):
                old_registration = registrations.get(current["instance_id"])
                if old_registration:
                    if old_registration["session_id"] != current["session_id"]:
                        raise RuntimeError("Old ANSA session identity changed; recovery required")
                    old_connection = self._connect(old_registration)
                    old_auth = old_connection.call("authorization")
                    if old_auth and old_auth.get("active"):
                        if (old_auth.get("backend_id"), old_auth.get("generation")) != (current["backend_id"], current["generation"]):
                            raise RuntimeError("Residual authorization differs from the database")
                        # A repeated panel click may refresh a live grant, never recover a lost one.
                        if (alive and current["state"] == "active" and current["backend_id"] == self.backend_id
                                and all(current[k] == snapshot[k] for k in
                                        ("instance_id", "session_id", "pid", "process_start"))
                                and snapshot.get("authorization") == old_auth
                                and old_connection is candidate):
                            self._panel_model = (instance_id, snapshot["model"])
                            self._panel_snapshot = snapshot
                            candidate.panel_state_signature = None
                            return snapshot
                        try:
                            old_connection.call("revoke", backend_id=current["backend_id"])
                        except (RuntimeError, OSError):
                            pass  # Query the authoritative state; never infer cancellation.
                        remaining = old_connection.call("authorization")
                        if remaining and remaining.get("active"):
                            raise RuntimeError("Old target revocation was not confirmed")
                else:
                    if same_process_alive(current.get("pid"), current.get("process_start")):
                        closed_file = self.runtime_home / "instances" / current["instance_id"] / "sessions" / current["session_id"] / "closed.json"
                        if not closed_file.is_file():
                            raise RuntimeError("Old target is alive without a confirmed executor shutdown")
                        verify_private_path(closed_file)
                        closed = json.loads(closed_file.read_text(encoding="utf-8"))
                        if any(closed.get(k) != current.get(k) for k in ("pid", "process_start", "instance_id", "session_id")) or closed.get("executor_stopped") is not True:
                            raise RuntimeError("Old executor shutdown identity is not confirmed")
                self.store.record(current["backend_id"], current["instance_id"], current["session_id"],
                                  current["generation"], "revoked", "revocation or process exit confirmed",
                                  pid=current.get("pid"), process_start=current.get("process_start"))
            generation = (current["generation"] if current else 0) + 1
            self.store.record(self.backend_id, snapshot["instance_id"], snapshot["session_id"], generation, "intent",
                              pid=snapshot["pid"], process_start=snapshot["process_start"])
            authorization = {"backend_id": self.backend_id, "generation": generation, "active": True}
            try:
                candidate.call("grant", expected={k: snapshot[k] for k in ("pid", "process_start", "instance_id", "session_id")},
                               authorization=authorization)
            except (RuntimeError, OSError):
                pass  # Lost acknowledgement is resolved by the following state query.
            confirmed = candidate.call("authorization")
            if confirmed != authorization:
                raise RuntimeError("Grant acknowledgement did not match ANSA state")
            self.store.record(self.backend_id, snapshot["instance_id"], snapshot["session_id"], generation, "active",
                              pid=snapshot["pid"], process_start=snapshot["process_start"])
            self._panel_model = (snapshot["instance_id"], snapshot["model"])
            self._panel_snapshot = {**snapshot, "authorization": confirmed}
            return snapshot

    @staticmethod
    def _check_identity(snapshot, registration):
        for key in ("pid", "process_start", "instance_id", "session_id"):
            if snapshot.get(key) != registration.get(key):
                raise ContextMismatchError("Main-thread target identity differs from registration")
        if not snapshot.get("main_thread"):
            raise ContextMismatchError("ANSA probe did not execute on the main thread")

    def status(self):
        with self._lock:
            current = self.store.current()
            available = []
            active = None
            active_model = None
            registrations = self.discover()
            self._prune_connection_state(registrations)
            for registration in registrations:
                entry = {k: registration[k] for k in ("instance_id", "session_id", "pid", "process_start")}
                entry.update(purpose=registration.get("purpose", "manual"),
                             launch_id=registration.get("launch_id"), selectable=False)
                stage = "connect"
                try:
                    connection = self._connect(registration)
                    stage = "main_thread_probe"
                    snapshot = connection.call("probe")
                    self._check_identity(snapshot, registration)
                    entry["selectable"] = bool(entry["purpose"] == "interactive"
                                               and snapshot.get("model_counts") == [1]
                                               and not snapshot.get("multiple_models_seen")
                                               and not snapshot.get("stopped") and not snapshot.get("persistence_blocked"))
                    entry.update(ready=True, connection_state="unbound", deck=snapshot["deck"], deck_name=snapshot.get("deck_name"),
                                 version=snapshot.get("version"), model=snapshot["model"],
                                 bridge_revision=snapshot.get("bridge_revision"))
                    if (current and current["state"] == "active" and current["backend_id"] == self.backend_id
                            and all(snapshot[k] == current[k] for k in ("instance_id", "session_id", "pid", "process_start"))
                            and snapshot["authorization"] == {"backend_id": self.backend_id, "generation": current["generation"], "active": True}):
                        active, active_model = current, snapshot["model"]
                        entry["connection_state"] = "bound"
                except Exception as exc:
                    entry.update(ready=False, connection_state="unavailable", failure_stage=stage, error=str(exc))
                available.append(entry)
            pending, historical = [], []
            for record in self.tasks.pending():
                group = historical if historical_unknown(record) else pending
                group.append({"task_id": record["task_id"], "state": record["state"],
                              "cancel_pending": record["cancel_pending"], "target": record["task"]["target"]})
            stale = bool(current and current["state"] in ("intent", "active") and not active)
            exited = stale and executor_exited(current)
            return {"backend_id": self.backend_id, "active_target": active,
                    "backend_revision": COMPONENT_REVISION,
                    "active_model": active_model,
                    "recovery_required": stale and (not exited or bool(pending)),
                    "previous_target_exited": exited, "historical_unknown": historical,
                    "selection_token": selection_key(self.backend_id, current, available),
                    "instances": available, "last_error": self.last_error,
                    "dispatch_blocked": self.dispatch_blocked,
                    "connection_diagnostics": self._connection_diagnostics_snapshot(),
                    "tasks": pending}

    def model_snapshot(self, expected_target, reuse_operation_ids=None):
        with self._lock:
            current = self.store.current()
            if not current or current["state"] != "active" or current["backend_id"] != self.backend_id:
                raise ContextMismatchError("No ANSA instance is bound by its panel")
            if any(expected_target.get(k) != current[k] for k in ("backend_id", "instance_id", "session_id", "generation")):
                raise ContextMismatchError("Target context is missing or stale")
            registration = next((r for r in self.discover() if r["instance_id"] == current["instance_id"]), None)
            if not registration:
                raise ConnectionError("Bound ANSA registration is unavailable")
            connection = self._connect(registration)
            authorization = connection.call("authorization")
            if authorization != {"backend_id": current["backend_id"], "generation": current["generation"], "active": True}:
                raise ContextMismatchError("ANSA authorization differs from the active binding")
            snapshot = connection.call("model_snapshot", expected_target=expected_target)
            self._check_identity(snapshot, registration)
            self._panel_model = (snapshot["instance_id"], snapshot["model"])
            self._panel_snapshot = snapshot
            if reuse_operation_ids is not None:
                from .context_reuse import recover
                return {**snapshot, "reuse": recover(self.tasks, expected_target, snapshot, reuse_operation_ids)}
            return snapshot

    def panel_show(self, expected_target):
        with self._lock:
            self.model_snapshot(expected_target)
            connection = self.connections.get(expected_target["instance_id"])
            if connection is None or connection.closed:
                raise ConnectionError("Bound ANSA bridge is unavailable")
            return connection.call("panel_show", expected_target=expected_target)

    def close(self):
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self._stop_scheduler.set()
            for connection in self.connections.values():
                connection.close()
        self._scheduler.join(timeout=10)
        self._discovery.join(timeout=10)
        with self._lock:
            self.tasks.close()
            self.memory.close()
            self.store.close()
            self.lock.close()
