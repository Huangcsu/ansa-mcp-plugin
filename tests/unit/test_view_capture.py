"""Checks for ANSA canvas capture and delivery through the durable MCP task."""

from base64 import b64decode, b64encode
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock

from ansa_mcp_bridge.operations.view_capture import _MAX_PNG_BYTES, capture
from ansa_mcp_plugin.__main__ import create_server
from ansa_mcp_shared.operations import writes_model


PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jg1sAAAAASUVORK5CYII="
)


class ViewCaptureChecks(TestCase):
    def test_current_image_uses_smaller_size_only_when_needed(self):
        base, utils = Mock(), Mock()
        paths = []

        def snapshot(path, **options):
            paths.append(Path(path))
            self.assertEqual(options["image_format"], "PNG")
            self.assertIs(options["copy_to_clipboard"], False)
            oversized = PNG[:16] + pack(">II", 2000, 1000) + b"x" * _MAX_PNG_BYTES
            payload = oversized if len(paths) == 1 else PNG
            Path(path).write_bytes(payload)
            return 0

        utils.SnapShot.side_effect = snapshot
        result = capture(base, utils, {"view": "current"})
        self.assertFalse(writes_model("view_capture"))
        self.assertEqual(base.mock_calls, [])
        self.assertEqual(b64decode(result["png_base64"]), PNG)
        self.assertEqual(result["sha256"], sha256(PNG).hexdigest())
        first, second = utils.SnapShot.call_args_list
        self.assertNotIn("image_size", first.kwargs)
        self.assertEqual(second.kwargs["image_size"], (1280, 640))
        self.assertFalse(any(path.exists() for path in paths))

    def test_focus_checks_visibility_before_zoom_and_restores_after_failure(self):
        base, utils = Mock(), Mock()
        params = {"view": "current", "focus": {"deck": 1, "entity_type": "SHELL", "entity_ids": [7]}}
        base.CurrentDeck.return_value = 1
        base.GetEntityCardValues.return_value = {"__id__": 7, "__type__": "SHELL"}
        base.IsEntityVisible.return_value = False
        with self.assertRaisesRegex(ValueError, "visible entities"):
            capture(base, utils, params)
        base.ZoomInEnt.assert_not_called()
        utils.SnapShot.assert_not_called()

        base.IsEntityVisible.return_value = True
        base.BoundBox.return_value = [0, 0, 0, 1, 2, 0]
        base.GetViewAngles.return_value = [12, 16, 21]
        zoom = list(range(9))
        base.GetZoom.side_effect = [zoom, list(range(1, 10)), zoom]
        base.GetCameraVectors.return_value = [[0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]]
        base.SetViewAngles.return_value = base.SetZoom.return_value = base.ZoomInEnt.return_value = 1
        utils.SnapShot.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "SnapShot did not produce"):
            capture(base, utils, params)
        base.ZoomInEnt.assert_called_once_with([base.GetEntity.return_value])
        base.ZoomAll.assert_not_called()
        base.SetZoom.assert_called_once_with(zoom)

    def test_preset_restores_view_after_capture_failure(self):
        base, utils = Mock(), Mock()
        base.GetViewAngles.return_value = [12, 16, 21]
        original_zoom = list(range(9))
        base.GetZoom.side_effect = [original_zoom, list(range(1, 10)), original_zoom]
        base.GetCameraVectors.return_value = [[0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]]
        base.SetViewAngles.return_value = 1
        base.ZoomAll.return_value = 1
        base.SetZoom.return_value = 1
        utils.SnapShot.return_value = 1

        with self.assertRaisesRegex(RuntimeError, "SnapShot did not produce"):
            capture(base, utils, {"view": "top"})

        first, restore = base.SetViewAngles.call_args_list
        self.assertEqual(first.kwargs, {"f_key": "F1"})
        self.assertEqual(restore.kwargs, {"rot_x": 12, "rot_y": 16, "rot_z": 21})
        base.SetZoom.assert_called_once_with(original_zoom)


class ViewCaptureMcpChecks(IsolatedAsyncioTestCase):
    async def test_query_attaches_image_only_for_successful_original_capture(self):
        service = Mock()
        target = {"backend_id": "backend", "instance_id": "ansa", "session_id": "session", "generation": 2}
        model = {"epoch": 4}
        task = {"tool": "view_capture", "target": target, "model": model}
        record = {
            "task": task, "operation_id": "capture", "task_id": "task",
            "state": "queued", "result": None, "dispatch": "sent", "acked": False, "cancel_pending": False,
        }
        service.submit_task.return_value = record
        server = create_server(service, tool_profile="volume-mesh", short_read_wait_ms=0)
        submitted = await server.call_tool("ansa_view_capture", {
            "operation_id": "capture", "expected_target": target, "expected_model": model,
        })
        self.assertEqual(submitted.structuredContent["status"], "queued")
        service.submit_task.assert_called_once_with("view_capture", {"view": "current"}, "capture", target, model, 300)

        blob = b64encode(PNG).decode("ascii")
        payload = {"png_base64": blob, "width": 1}
        service.query_task.return_value = {**record, "state": "succeeded", "result": payload}
        response = await server.call_tool("ansa_task_query", {"task_id": "task"})
        text, image = response.content
        self.assertEqual(image.mimeType, "image/png")
        self.assertEqual(b64decode(image.data), PNG)
        self.assertEqual(json.loads(text.text), response.structuredContent)
        self.assertNotIn("png_base64", text.text)
        self.assertEqual(payload["png_base64"], blob)

        service.query_task.return_value = {**record, "state": "failed",
                                           "result": {"operation_result": payload}, "error": "stale"}
        failure = await server.call_tool("ansa_task_query", {"task_id": "task"})
        self.assertTrue(failure.isError)
        self.assertEqual(len(failure.content), 1)
        self.assertNotIn("png_base64", failure.content[0].text)
