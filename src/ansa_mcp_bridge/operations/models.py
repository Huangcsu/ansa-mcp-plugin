"""Explicit preservation before controlled model replacement."""
from pathlib import Path


def execute(state, tool, params):
    state.assert_main()
    from ansa import base, constants, session
    from . import _component_has_reparse_point, _model_save
    path = None
    expected_source_sha256 = params.get("expected_source_sha256")
    source_fingerprint = None
    if tool == "model_open":
        value = params["path"]
        path = Path(value)
        if not path.is_absolute() or path.suffix.casefold() != ".ansa" or not path.is_file():
            raise ValueError("Open requires an existing absolute .ansa file")
        if _component_has_reparse_point(path) or ".." in path.parts:
            raise ValueError("Open refuses reparse or traversal paths")
        if expected_source_sha256 is not None:
            if (type(expected_source_sha256) is not str or len(expected_source_sha256) != 64
                    or any(char not in "0123456789abcdef" for char in expected_source_sha256)):
                raise ValueError("expected_source_sha256 must be a lowercase SHA-256 digest")
            from .model_files import _fingerprint, _input_path
            source_fingerprint = _fingerprint(_input_path(value))
            if source_fingerprint["sha256"] != expected_source_sha256:
                raise ValueError(".ansa source SHA-256 differs from the approved checkpoint")
    preservation = params.get("preservation", "backup")
    backup = None
    if preservation == "backup":
        if not params.get("backup_path"):
            raise ValueError("backup_path is required; default preservation never discards unsaved data")
        if path and Path(params["backup_path"]).resolve() == path.resolve():
            raise ValueError("Backup must not overwrite the file to open")
        backup = _model_save(base, constants, {"path": params["backup_path"], "overwrite": False})
        if Path(backup["path"]).stat().st_size == 0:
            raise RuntimeError("Backup is empty; model was not replaced")
    elif preservation != "discard":
        raise ValueError("preservation must be backup or explicit discard")
    if tool == "model_new":
        state.invalidate_model()
        status = session.New("discard")
        if status != 0:
            raise RuntimeError(f"New returned {status}; inspect model_after before any further operation")
        if backup is not None:
            from .model_files import new_model_baseline
            state.new_model_baseline = new_model_baseline(state, base)
    elif tool == "model_open":
        if expected_source_sha256 is not None:
            from .model_files import _fingerprint, _input_path
            source_fingerprint = _fingerprint(_input_path(str(path)))
            if source_fingerprint["sha256"] != expected_source_sha256:
                raise ValueError(".ansa source SHA-256 differs from the approved checkpoint")
        state.invalidate_model()
        status = base.Open(str(path))
        if status != 0:
            raise RuntimeError(f"Open returned {status}; inspect model_after before any further operation")
        if Path(base.DataBaseName()).resolve() != path.resolve():
            raise RuntimeError("Open did not select the requested database")
    else:
        raise ValueError("Unsupported model replacement operation")
    result = {"action": tool, "path": str(path) if path else None, "return_code": status, "backup": backup}
    if source_fingerprint is not None:
        result["source_sha256"] = source_fingerprint["sha256"]
    return result
