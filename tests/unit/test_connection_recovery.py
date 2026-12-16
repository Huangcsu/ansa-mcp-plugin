"""Focused regressions for bridge connection retries and diagnostics."""

import queue
import socket
import threading
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ansa_mcp_plugin.backend.connection import BridgeConnection
from ansa_mcp_plugin.backend.instances import launch_status
from ansa_mcp_plugin.backend.service import Service


def registration(instance_id="instance", session_id="session", port=41001):
    return {
        "instance_id": instance_id,
        "session_id": session_id,
        "pid": 1234,
        "process_start": "123456",
        "port": port,
    }


class FakeSocket:
    def __init__(self):
        self.timeouts = []
        self.shutdown_called = False
        self.closed = False

    def settimeout(self, value):
        self.timeouts.append(value)

    def shutdown(self, how):
        self.shutdown_called = True

    def close(self):
        self.closed = True


def make_connection(sock=None):
    sock = sock or FakeSocket()
    sent = []

    def send(_sock, message):
        sent.append(message)

    def receive(_sock):
        return {
            "kind": "reply",
            "request_id": sent[0]["request_id"],
            "ok": True,
            "data": {"instance_id": "instance", "session_id": "session"},
        }

    with patch("ansa_mcp_plugin.backend.connection.socket.create_connection", return_value=sock) as create:
        with patch("ansa_mcp_plugin.backend.connection.send_frame", side_effect=send):
            with patch("ansa_mcp_plugin.backend.connection.recv_frame", side_effect=receive):
                with patch("ansa_mcp_plugin.backend.connection.validate", side_effect=lambda message: message):
                    connection = BridgeConnection(registration(), "a" * 64, Mock(), start_reader=False)
    return connection, sock, create


def make_service():
    service = object.__new__(Service)
    service._lock = threading.RLock()
    service.connections = {}
    service._connecting = set()
    service._connection_diagnostics = {}
    service.closed = False
    return service


class BridgeConnectionTimeoutTests(unittest.TestCase):
    def test_connection_and_authentication_have_separate_timeouts(self):
        connection, sock, create = make_connection()
        self.addCleanup(connection.close)

        self.assertEqual(create.call_args.kwargs["timeout"], 2)
        self.assertEqual(sock.timeouts[:2], [5, 5])

    def test_existing_positional_start_reader_argument_remains_compatible(self):
        sock = FakeSocket()
        sent = []
        with patch("ansa_mcp_plugin.backend.connection.socket.create_connection", return_value=sock):
            with patch("ansa_mcp_plugin.backend.connection.send_frame", side_effect=lambda _sock, msg: sent.append(msg)):
                with patch("ansa_mcp_plugin.backend.connection.recv_frame") as receive:
                    receive.side_effect = lambda _sock: {
                        "kind": "reply",
                        "request_id": sent[0]["request_id"],
                        "ok": True,
                        "data": {"instance_id": "instance", "session_id": "session"},
                    }
                    with patch("ansa_mcp_plugin.backend.connection.validate", side_effect=lambda message: message):
                        connection = BridgeConnection(registration(), "a" * 64, Mock(), None, 2, False)

        self.assertIsNone(connection.thread)
        connection.close()

    def test_connect_timeout_is_tagged_and_auth_timeout_closes_socket(self):
        connect_error = socket.timeout("connect deadline")
        with patch("ansa_mcp_plugin.backend.connection.socket.create_connection", side_effect=connect_error):
            with self.assertRaises(socket.timeout) as caught:
                BridgeConnection(registration(), "a" * 64, Mock(), start_reader=False)
        self.assertEqual(caught.exception.connection_stage, "connect")

        sock = FakeSocket()
        with patch("ansa_mcp_plugin.backend.connection.socket.create_connection", return_value=sock):
            with patch("ansa_mcp_plugin.backend.connection.send_frame"):
                with patch("ansa_mcp_plugin.backend.connection.recv_frame", side_effect=socket.timeout("auth deadline")):
                    with patch("ansa_mcp_plugin.backend.connection.validate", side_effect=lambda message: message):
                        with self.assertRaises(socket.timeout) as caught:
                            BridgeConnection(registration(), "a" * 64, Mock(), start_reader=False)
        self.assertEqual(caught.exception.connection_stage, "authentication")
        self.assertTrue(sock.closed)

    def test_reader_exit_closes_socket_and_preserves_disconnect_reason(self):
        connection, sock, _ = make_connection()
        receiver = queue.Queue(maxsize=1)
        connection.pending["pending-id"] = receiver
        with patch("ansa_mcp_plugin.backend.connection.select.select", return_value=([sock], [], [])):
            with patch("ansa_mcp_plugin.backend.connection.recv_frame", side_effect=EOFError("peer closed")):
                connection._reader()

        self.assertTrue(connection.closed)
        self.assertTrue(sock.closed)
        self.assertEqual(connection.failure_stage, "reader")
        self.assertEqual(connection.failure_reason, "peer closed")
        self.assertIn("peer closed", receiver.get_nowait()["error"])


class ServiceConnectionRecoveryTests(unittest.TestCase):
    @patch("ansa_mcp_plugin.backend.tasks.same_process_alive")
    def test_only_verified_exit_allows_handoff_without_replaying_unknown(self, alive):
        service = make_service()
        service.backend_id = "new"
        service.dispatch_blocked = False
        service.last_error = None
        service.store = Mock()
        old = dict(registration("old"), state="active", generation=1, backend_id="old")
        service.store.current.return_value = old
        service.tasks = Mock()
        record = {"task_id": "prior", "state": "unknown", "dispatch": "sent", "cancel_pending": True,
                  "task": {"identity": dict(registration("earlier"), pid=42), "target": {"instance_id": "earlier"}}}
        service.tasks.pending.return_value = [record]
        candidate = dict(registration("fresh"), pid=777, purpose="interactive")
        service.discover = Mock(return_value=[candidate])
        service._connect = Mock()
        service._connect.return_value.call.return_value = {
            **candidate, "deck": 1, "model": {"epoch": 1}, "model_counts": [1], "main_thread": True}
        service.bind = Mock()
        alive.side_effect = PermissionError()
        service._auto_select(candidate)
        self.assertTrue(service.status()["recovery_required"])
        alive.side_effect = lambda pid, start: pid == 42
        service._auto_select(candidate)
        service.bind.assert_not_called()
        self.assertEqual(service.status()["tasks"][0]["task_id"], "prior")
        alive.side_effect = None
        alive.return_value = False
        status = service.status()
        self.assertFalse(status["recovery_required"])
        self.assertTrue(status["previous_target_exited"])
        self.assertEqual(status["tasks"], [])
        self.assertTrue(status["historical_unknown"][0]["cancel_pending"])
        service._task_connection = Mock()
        service._sync_task(record)
        service._task_connection.assert_not_called()
        service.tasks.unknown.assert_not_called()
        service._auto_select(candidate)
        service.bind.assert_called_once_with("fresh", automatic=True)

    def test_panel_locates_only_the_bound_original_quality_scope(self):
        service = make_service()
        service.backend_id = "back"
        service.closed = False
        conn = SimpleNamespace(registration=registration())
        service.connections["instance"] = conn
        target = dict(instance_id="instance", session_id="session", generation=2, backend_id="back")
        service.store = Mock()
        service.store.current.return_value = {**registration(), **target, "state": "active"}
        params = {"deck": 1, "entity_ids": [11, 12], "profile": {"element_family": "shell"}}
        report = {"summary": {"checked_count": 2, "failed_count": 1}, "complete": True,
                  "scope_sha256": "f" * 64, "entity_ids": [11, 12]}
        task = {"target": target, "tool": "quality_report", "params": params, "model": {"epoch": 9}}
        service.tasks = Mock()
        service.tasks.get.return_value = {"task": task, "state": "succeeded", "result": report}
        service.tasks.busy.return_value = []
        service._notify_panels = Mock()
        service.submit_task = Mock()
        service._panel_action(conn, "locate", "report")
        service.submit_task.assert_called_once_with(
            "quality_locate", {**params, "expected_scope_sha256": "f" * 64},
            "panel-locate-report", target, {"epoch": 9})
        report["complete"] = False
        service._panel_action(conn, "locate", "report")
        self.assertEqual(service.submit_task.call_count, 1)
        service.query_task = Mock(return_value={"state": "unknown"})
        service._panel_action(conn, "query", "report")
        service.query_task.assert_called_once_with(task_id="report")
        self.assertEqual(service.submit_task.call_count, 1)

    @patch("ansa_mcp_plugin.backend.instances.time.time")
    def test_license_retry_before_bridge_registration(self, clock):
        with TemporaryDirectory() as home:
            root = Path(home)
            folder = root / "launches" / sha256(b"retry").hexdigest()
            folder.mkdir(parents=True)
            (folder / "intent.json").write_text('{"launch_id":"test","created_at":0}')
            log = folder / "startup.log"
            failure = b"Feature ANSA: failed to register after 33 seconds\n"
            log.write_bytes(failure)
            clock.return_value = 34
            self.assertEqual(launch_status(root, "retry", [])["state"], "waiting_registration")
            clock.return_value = 121
            self.assertEqual(launch_status(root, "retry", [])["state"], "license_failed")
            log.write_bytes(failure + b"Feature ANSA: successfully registered in 0 seconds\n")
            self.assertEqual(launch_status(root, "retry", [])["state"], "unknown")

    def test_multiple_windows_require_fresh_selection_and_never_follow_list_order(self):
        service = make_service()
        service.backend_id = "backend"
        service.dispatch_blocked = False
        service.last_error = None
        service.store = Mock()
        service.store.current.return_value = None
        service.tasks = Mock()
        service.tasks.pending.return_value = []
        a = dict(registration("a"), purpose="interactive")
        b = dict(registration("b", "second"), purpose="interactive", pid=777)
        service.discover = Mock(return_value=[a, b])
        service.bind = Mock()
        epochs = {"a": 1, "b": 1}
        service._connect = lambda row: SimpleNamespace(call=lambda kind: {
            **row, "deck": 1, "main_thread": True, "model_counts": [1],
            "model": {"epoch": epochs[row["instance_id"]]}})
        service._auto_select(a)
        service.bind.assert_not_called()
        key = service.status()["selection_token"]
        service.discover.return_value = [b, a]
        self.assertEqual(service.status()["selection_token"], key)
        epochs["b"] += 1
        with self.assertRaisesRegex(ValueError, "expired"):
            service.target_select("b", key)
        service.bind.assert_not_called()
        service.target_select("b", service.status()["selection_token"])
        self.assertEqual(service.bind.call_args.args, ("b",))

    def test_discovery_and_status_do_not_start_two_handshakes(self):
        service = make_service()
        service.token = 'a' * 64
        service.backend_id = 'backend'
        service._panel_bind = Mock()
        target = registration()
        entered, release = threading.Event(), threading.Event()
        candidate = Mock(registration=target, closed=False)
        outcome = []
        def connect(*args, **kwargs):
            entered.set()
            if not release.wait(2):
                raise TimeoutError('test did not release authentication')
            return candidate
        def discover():
            outcome.append(service._connect(target))
        with patch('ansa_mcp_plugin.backend.service.BridgeConnection', side_effect=connect) as factory:
            worker = threading.Thread(target=discover)
            worker.start()
            try:
                self.assertTrue(entered.wait(1))
                with self.assertRaisesRegex(ConnectionError, 'being established'):
                    service._connect(target)
            finally:
                release.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcome, [candidate])
            factory.assert_called_once()
            self.assertIs(service._connect(target), candidate)
            self.assertEqual(service._connecting, set())

    def test_authentication_failure_reaches_status_and_suppresses_early_retry(self):
        service = make_service()
        target = registration()
        service.token = "a" * 64
        service.backend_id = "backend"
        service._panel_bind = Mock()
        service.store = SimpleNamespace(current=lambda: None)
        service.tasks = SimpleNamespace(pending=lambda: [])
        service.last_error = None
        service.dispatch_blocked = False
        service.discover = lambda: [target]
        failure = PermissionError("invalid token")
        failure.connection_stage = "authentication"

        with patch("ansa_mcp_plugin.backend.service.time.monotonic", return_value=100.0):
            with patch("ansa_mcp_plugin.backend.service.BridgeConnection", side_effect=failure) as factory:
                with self.assertRaises(PermissionError):
                    service._connect(target)
                with patch("ansa_mcp_plugin.backend.service.time.monotonic", return_value=100.5):
                    status = service.status()

        diagnostic = status["connection_diagnostics"]["instance"]
        self.assertEqual(diagnostic["failure_stage"], "authentication")
        self.assertEqual(diagnostic["failure_reason"], "invalid token")
        self.assertEqual(diagnostic["failure_count"], 1)
        self.assertEqual(diagnostic["retry_in_seconds"], 0.5)
        self.assertFalse(status["instances"][0]["ready"])
        self.assertEqual(factory.call_count, 1)

    def test_backoff_caps_at_fifteen_seconds_and_status_exposes_remaining_time(self):
        service = make_service()
        target = registration()
        expected_delays = (1, 2, 4, 8, 15, 15)
        for count, delay in enumerate(expected_delays, 1):
            now = 1000.0 + count * 20
            with patch("ansa_mcp_plugin.backend.service.time.monotonic", return_value=now):
                service._record_connection_failure(target, "authentication", PermissionError("denied"))
            diagnostic = service._connection_diagnostics["instance"]
            self.assertEqual(diagnostic["failure_count"], count)
            self.assertEqual(diagnostic["retry_at"] - now, delay)

        service.backend_id = "backend"
        service.store = SimpleNamespace(current=lambda: None)
        service.tasks = SimpleNamespace(pending=lambda: [])
        service.last_error = None
        service.dispatch_blocked = False
        service.discover = lambda: [target]
        service._connect = Mock(side_effect=ConnectionError("retry scheduled"))
        with patch("ansa_mcp_plugin.backend.service.time.monotonic", return_value=now + 2):
            status = service.status()

        diagnostic = status["connection_diagnostics"]["instance"]
        self.assertEqual(diagnostic["failure_stage"], "authentication")
        self.assertEqual(diagnostic["failure_reason"], "denied")
        self.assertEqual(diagnostic["failure_count"], 6)
        self.assertEqual(diagnostic["retry_in_seconds"], 13)

    def test_discovery_honors_backoff_without_binding_or_replaying_requests(self):
        service = make_service()
        target = registration()
        now = [0.0]

        class StopAfterBackoff:
            def __init__(self):
                self.times = (0.0, 0.5, 1.0)
                self.index = 0

            def wait(self, _interval):
                if self.index == len(self.times):
                    return True
                now[0] = self.times[self.index]
                self.index += 1
                return False

        candidate = Mock()
        candidate.registration = target
        candidate.closed = False
        candidate.failure_reason = None
        candidate.start_reader = Mock()
        candidate.call = Mock()
        service._stop_scheduler = StopAfterBackoff()
        service.discover = Mock(return_value=[target])
        service.token = "a" * 64
        service.backend_id = "backend"
        service._panel_bind = Mock()
        with patch("ansa_mcp_plugin.backend.service.time.monotonic", side_effect=lambda: now[0]):
            with patch("ansa_mcp_plugin.backend.service.BridgeConnection", side_effect=[OSError("refused"), candidate]) as factory:
                service._discover_loop()

        self.assertEqual(factory.call_count, 2)
        self.assertNotIn("instance", service._connection_diagnostics)
        self.assertIs(service.connections["instance"], candidate)
        candidate.start_reader.assert_called_once_with()
        candidate.call.assert_not_called()
        service._panel_bind.assert_not_called()

    def test_stale_instances_are_removed_from_connections_and_diagnostics(self):
        service = make_service()
        active = registration("active")
        stale = registration("stale")
        active_connection = Mock(registration=active)
        stale_connection = Mock(registration=stale)
        service.connections = {"active": active_connection, "stale": stale_connection}
        service._connection_diagnostics = {
            "active": {"registration": service._registration_identity(active), "failure_count": 1},
            "stale": {"registration": service._registration_identity(stale), "failure_count": 9},
        }

        service._prune_connection_state([active])

        self.assertEqual(set(service.connections), {"active"})
        self.assertEqual(set(service._connection_diagnostics), {"active"})
        stale_connection.close.assert_called_once_with()
        active_connection.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
