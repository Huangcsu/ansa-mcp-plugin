"""Interactive ANSA discovery and Windows GUI startup. No model commands here."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

from ansa_mcp_shared.identity import same_process_alive


def selection_key(backend_id, current, instances):
    rows = sorted((item["instance_id"], item["session_id"], item["pid"], item["process_start"],
                   item.get("ready"), item.get("purpose"), item.get("selectable"),
                   (item.get("model") or {}).get("epoch")) for item in instances)
    data = json.dumps([backend_id, current, rows], sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def launcher():
    root = Path(os.environ.get("ANSA_MCP_ANSA_ROOT") or
                Path.home() / "AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0")
    path = root / "ansa64.bat"
    if os.name != "nt" or not root.is_absolute() or not path.is_file():
        raise ValueError("Configure ANSA_MCP_ANSA_ROOT on the Windows backend before launching ANSA")
    return path.resolve()


def startup_script(home, marker=None, folder=None):
    root = Path(os.environ.get("ANSA_MCP_BRIDGE_ROOT") or Path(__file__).resolve().parents[2])
    if not root.is_absolute() or not (root / "ansa_mcp_bridge/bootstrap.py").is_file():
        raise ValueError("Set ANSA_MCP_BRIDGE_ROOT to the installed native module root")
    identity = ""
    if marker:
        identity = (f"os.environ['ANSA_MCP_LAUNCH_ID'] = {marker!r}\n"
                    f"os.environ['ANSA_MCP_LAUNCH_DIR'] = {str(folder)!r}\n")
    return (
        "import os, sys\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        + identity +
        "from ansa_mcp_bridge import bootstrap\n"
        f"bridge = bootstrap.start({str(home)!r}, show=False, interactive=True)\n"
        "bridge._native_panel_enabled = True\n"
    )


def launch(home, operation_id):
    """Create an immutable launch intent before spawning. Only known launcher options are accepted."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", operation_id):
        raise ValueError("Invalid launch operation_id")
    folder = home / "launches" / hashlib.sha256(operation_id.encode()).hexdigest()
    intent = folder / "intent.json"
    if folder.exists():
        if not intent.is_file():
            raise RuntimeError("Launch intent incomplete; inspect the original operation before retrying")
        return json.loads(intent.read_text(encoding="utf-8"))
    exe = launcher()
    marker = uuid.uuid4().hex
    translator = folder / ("mcp_" + marker + ".py")
    if re.search(r'[%!^&|<>"\r\n()]', str(translator) + str(exe)):
        raise ValueError("ANSA batch launcher paths cannot contain shell metacharacters")
    script = startup_script(home, marker, folder)
    folder.mkdir(parents=True, exist_ok=False)
    # Use ANSA's TRANSL hook for bridge registration only. File paths for CAD
    # are deliberately never passed through a Windows command line.
    translator.write_text(script, encoding="utf-8")
    receipt = dict(operation_id=operation_id, launch_id=marker, created_at=time.time(),
                   translator=str(translator))
    intent.write_text(json.dumps(receipt), encoding="utf-8")
    try:
        with (folder / "startup.log").open("xb") as log:
            proc = subprocess.Popen(
                [str(exe), "-translfp", str(translator), "-nolauncher", "--skip-release-highlights",
                 "--settings-profile", "default"],
                cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
    except OSError:
        (folder / "failed").touch()
        raise
    (folder / "launcher.pid").write_text(str(proc.pid), encoding="ascii")
    return receipt


def _license_failure(path):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 8192))
        log = stream.read()
        return log.rfind(b"Feature ANSA: failed to register") > log.rfind(
            b"Feature ANSA: successfully registered")


def launch_status(home, operation_id, instances):
    folder = home / "launches" / hashlib.sha256(operation_id.encode()).hexdigest()
    receipt = json.loads((folder / "intent.json").read_text(encoding="utf-8"))
    matches = [i for i in instances if i.get("launch_id") == receipt["launch_id"]]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous launch identity; no window selected")
    state = "waiting_registration"
    exit_path = folder / "exit.json"
    if exit_path.is_file():
        last = json.loads(exit_path.read_text(encoding="utf-8"))
        if last["launch_id"] != receipt["launch_id"]:
            raise ValueError("Exit receipt does not match launch")
        receipt["exit"] = last
        if not same_process_alive(last["pid"], last["process_start"]):
            return {**receipt, "state": "exited", "instance": None}
        state = "exit_pending"
    elif matches:
        state = "ready" if matches[0]["ready"] else "waiting_probe"
    elif (folder / "failed").exists():
        state = "failed"
    elif time.time() - receipt["created_at"] > 120:
        # ANSA can retry another license server before registering the bridge.
        log = folder / "startup.log"
        state = "license_failed" if log.exists() and _license_failure(log) else "unknown"
    return {**receipt, "state": state, "instance": matches[0] if matches else None}
