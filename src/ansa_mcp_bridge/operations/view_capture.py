"""Capture the bound ANSA graphics view without driving the desktop."""

from base64 import b64encode
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from struct import unpack_from
from tempfile import TemporaryDirectory

from ansa_mcp_shared.framing import MAX_FRAME_BYTES
from ..deck_adapter import mesh_cards
from .entity_catalog import resolved_bounds
from .inspection import _get_entity, _id_list, _params


_VIEWS = {"current": None, "top": "F1", "front": "F2", "left": "F3", "isometric": "F10"}
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
# Reserve room for base64 expansion and the enclosing task/bridge receipt.
_MAX_PNG_BYTES = MAX_FRAME_BYTES * 3 // 8
_MAX_NATIVE_EDGE = 4096


def _read_values(values, count, label):
    if (type(values) not in (list, tuple) or len(values) != count
            or any(type(value) not in (int, float) or not isfinite(value) for value in values)):
        raise RuntimeError(f"ANSA did not return readable {label}")
    return list(values)


def _camera_vectors(base):
    vectors = base.GetCameraVectors()
    if type(vectors) not in (list, tuple) or len(vectors) != 4:
        raise RuntimeError("ANSA did not return readable camera vectors")
    return [_read_values(vector, 3, "camera vector") for vector in vectors]


def _same(values, expected):
    return all(isclose(a, b, rel_tol=1e-9, abs_tol=1e-7) for a, b in zip(values, expected))


def _snapshot(utils, path, **resize):
    status = utils.SnapShot(str(path), image_format="PNG", copy_to_clipboard=False, **resize)
    if type(status) is not int or status != 0 or not path.is_file():
        raise RuntimeError(f"ANSA SnapShot did not produce a canvas image (status={status!r})")
    with path.open("rb") as stream:
        payload = stream.read(_MAX_PNG_BYTES + 1)
    if len(payload) < 33 or not payload.startswith(_PNG_HEADER):
        raise RuntimeError("ANSA SnapShot did not produce a PNG")
    width, height = unpack_from(">II", payload, 16)
    if not (width and height):
        raise RuntimeError("ANSA SnapShot returned invalid dimensions")
    return payload, width, height


def _capture_png(utils):
    with TemporaryDirectory(prefix="ansa-view-") as scratch:
        folder = Path(scratch)
        payload, width, height = _snapshot(utils, folder / "canvas.png")
        # A fixed aspect ratio can crop the geometry even after Zoom All.
        for index, edge in enumerate((1280, 960)):
            if len(payload) <= _MAX_PNG_BYTES and max(width, height) <= _MAX_NATIVE_EDGE:
                break
            scale = min(edge / max(width, height), 0.75)
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            payload, width, height = _snapshot(utils, folder / f"scaled-{index}.png", image_size=size)
    if len(payload) > _MAX_PNG_BYTES or max(width, height) > _MAX_NATIVE_EDGE:
        raise RuntimeError("ANSA canvas PNG exceeds the MCP image budget")
    if not payload.endswith(_PNG_END):
        raise RuntimeError("ANSA SnapShot did not produce a complete PNG")
    return {
        "mime_type": "image/png",
        "width": width,
        "height": height,
        "sha256": sha256(payload).hexdigest(),
        "size_bytes": len(payload),
        "png_base64": b64encode(payload).decode("ascii"),
    }


def _visible(base, entities, ids):
    hidden = [i for i, entity in zip(ids, entities) if base.IsEntityVisible(entity) is not True]
    if hidden:
        raise ValueError(f"View focus requires visible entities, check IDs: {hidden}")


def _focus(base, selection):
    _params(selection, ("deck", "entity_type", "entity_ids"))
    deck = selection["deck"]
    if type(deck) is not int or deck != base.CurrentDeck():
        raise ValueError("View focus deck does not match the current deck")
    kind = selection["entity_type"]
    if kind not in ("FACE", "SHELL", "SOLID"):
        raise ValueError("View focus requires FACE, SHELL or SOLID")
    ids = _id_list(selection["entity_ids"], "entity_ids", maximum=200)
    native = kind if kind == "FACE" else getattr(mesh_cards(deck), kind.lower() + "_type")
    entities = [_get_entity(base, deck, native, i)[0] for i in ids]
    _visible(base, entities, ids)
    return entities, {**selection, "native_type": native, "bounds": resolved_bounds(base, entities)}


def capture(base, utils, params):
    _params(params, ("view",), ("focus",))
    view = params["view"]
    if type(view) is not str or view not in _VIEWS:
        raise ValueError("Unsupported ANSA view")
    preset = _VIEWS[view]
    if preset is None and "focus" not in params:
        return {"view": view, "scope": "current_display", **_capture_png(utils)}

    entities, focus = _focus(base, params["focus"]) if "focus" in params else (None, None)
    angles = _read_values(base.GetViewAngles(), 3, "view angles")
    zoom = _read_values(base.GetZoom(), 9, "view limits and rotation center")
    vectors = _camera_vectors(base)
    try:
        if preset is not None and base.SetViewAngles(f_key=preset) != 1:
            raise RuntimeError(f"ANSA could not set the {view} view")
        if entities is not None:
            if base.ZoomInEnt(entities) != 1:
                raise RuntimeError("ANSA could not zoom to the requested entities")
        elif base.ZoomAll() != 1:
            raise RuntimeError(f"ANSA could not fit the {view} view")
        image = _capture_png(utils)
    finally:
        status = base.SetViewAngles(rot_x=angles[0], rot_y=angles[1], rot_z=angles[2])
        actual_zoom = _read_values(base.GetZoom(), 9, "view limits and rotation center")
        if not _same(actual_zoom, zoom):
            if base.SetZoom(zoom) != 1:
                raise RuntimeError("ANSA could not restore the original view limits")
        camera = _camera_vectors(base)
        if (status != 1
                or not _same(_read_values(base.GetZoom(), 9, "view limits and rotation center"), zoom)
                or not all(_same(actual, expected) for actual, expected in zip(camera, vectors))):
            raise RuntimeError("ANSA could not verify restoration of the original camera")
    if focus is not None:
        _visible(base, entities, focus["entity_ids"])
        return {"view": view, "scope": "entity_focus", "camera_restored": True,
                "focus": {**focus, "visible_before_and_after": True}, **image}
    return {"view": view, "scope": "current_display", "camera_restored": True, **image}
