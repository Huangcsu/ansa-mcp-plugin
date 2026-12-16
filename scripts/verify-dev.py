"""在可复用的独立 ANSA 窗口中执行定向 MCP 校核。"""

import argparse
import asyncio
from contextlib import closing
from datetime import timedelta
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests" / "integration")]

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ansa_mcp_plugin.backend.lock import BackendLock
from ansa_mcp_plugin.backend.security import ensure_private_directory, ensure_safe_parent, verify_private_path
from ansa_mcp_plugin.backend.shared_client import shutdown_existing
from ansa_mcp_shared.identity import process_start_filetime, same_process_alive
from stage_three_ansa import McpHarness, _ansa_root, _bind_for_run, _bounded_grpc, _free_port, _verify_program_arguments


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def error_message(error):
    if isinstance(error, BaseExceptionGroup):
        return "\n".join(error_message(item) for item in error.exceptions)
    return str(error) or type(error).__name__


def bridge_sources():
    source = ROOT / "src"
    entry = ROOT / "packaging" / "ansa" / "AnsaMcpPluginDev.py"
    files = [entry]
    for package in ("ansa_mcp_bridge", "ansa_mcp_shared"):
        files.extend((source / package).rglob("*.py"))
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    panel = source / "ansa_mcp_bridge" / "ui" / "native_panel.py"
    return digest.hexdigest(), hashlib.sha256(panel.read_bytes()).hexdigest()


def launch_window(slot, launcher, fixture):
    port = _free_port()
    launch = slot / ("window-" + uuid.uuid4().hex)
    launch.mkdir()
    marker = launch / "verify_dev_translator.py"
    marker.write_text("# Unique marker for the verify-dev ANSA window.\n", encoding="ascii")
    arguments = ["-grpcport", str(port), "-grpchost", "127.0.0.1", "-translfp", str(marker),
                 "-nolauncher", "--skip-release-highlights", "--settings-profile", "default",
                 "-i", str(fixture)]
    return {"launcher": str(launcher), "directory": str(launch), "translator": str(marker),
            "port": port, "arguments": arguments, "created_at": time.time()}


def start_window(launch):
    environment = {
        **os.environ,
        "ANSA_VERIFY_DEV_LAUNCH": json.dumps(
            {**launch, "arguments": subprocess.list2cmdline(launch["arguments"])}
        ),
        "ANSA_MCP_SUM_AUTO_POLL": "0",
        "ANSA_MCP_SUM_HOME": str(Path(launch["directory"]) / "unused-legacy-runtime"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Pass data as environment values so the launcher never interpolates paths as PowerShell code.
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", """
        $ErrorActionPreference = 'Stop'
        $launch = ConvertFrom-Json -InputObject $env:ANSA_VERIFY_DEV_LAUNCH
        $null = Start-Process -FilePath $launch.launcher -ArgumentList $launch.arguments `
            -WorkingDirectory $launch.directory -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $launch.directory 'ansa.log') `
            -RedirectStandardError (Join-Path $launch.directory 'ansa.stderr.log')
        """],
        env=environment, check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )


def launch_still_present(launch):
    if time.time() - launch.get("created_at", 0) < 15:
        return True
    observed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", """
        $ErrorActionPreference = 'Stop'
        $sessionId = [Diagnostics.Process]::GetCurrentProcess().SessionId
        $filter = "SessionId = $sessionId AND (Name = 'ansa_win64.exe' OR Name = 'cmd.exe')"
        $processes = Get-CimInstance Win32_Process -Filter $filter
        if ($processes | Where-Object { -not $_.CommandLine -or
              $_.CommandLine.IndexOf($env:ANSA_VERIFY_DEV_MARKER, [StringComparison]::OrdinalIgnoreCase) -ge 0 }) {
            'present'
        } else { 'absent' }
        """],
        env={**os.environ, "ANSA_VERIFY_DEV_MARKER": launch["translator"]},
        check=True, capture_output=True, text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout.strip()
    if observed not in {"present", "absent"}:
        raise RuntimeError("无法确认上次启动是否仍在进行，保留原启动记录")
    return observed == "present"


def identify_window(runtime, launch, prior):
    helper, grpc, channel_factory = runtime
    with channel_factory(f"127.0.0.1:{launch['port']}", options=[("grpc.enable_http_proxy", 0)]) as channel:
        try:
            grpc.channel_ready_future(channel).result(timeout=60)
        except grpc.FutureTimeoutError as exc:
            raise RuntimeError(f"独立 ANSA 窗口尚未就绪，请检查 {launch['directory']} 中的启动日志") from exc
    observed = helper.rpc(launch["port"], helper.remote_basic)
    _verify_program_arguments(observed, Path(launch["translator"]), launch["port"])
    if observed["program_args"][1:] != launch["arguments"]:
        raise RuntimeError("独立窗口的完整启动参数与记录不一致")
    pid = observed["pid"]
    identity = {"pid": pid, "process_start": process_start_filetime(pid),
                "program_args": observed["program_args"]}
    if prior and prior != identity:
        raise RuntimeError("独立窗口的进程身份与记录不一致")
    return identity


def prepare_bridge(identity, fixture, entry_path, runtime_home, bridge_sha, panel_sha):
    import importlib.util
    import os
    from pathlib import Path
    import sys
    import threading
    from ansa import base, session

    if (os.getpid() != identity["pid"] or threading.current_thread() is not threading.main_thread()
            or [str(arg) for arg in session.ProgramArguments()] != identity["program_args"]):
        raise RuntimeError("执行前 ANSA 进程或主线程身份不一致")
    if Path(base.DataBaseName() or "").resolve() != Path(fixture).resolve():
        raise RuntimeError("开发窗口中未打开槽位夹具。请检查启动日志、恢复原夹具或使用新的 --slot")
    spec = importlib.util.spec_from_file_location("_ansa_verify_dev_entry", entry_path)
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    entry._require_legacy_sum_stopped()
    config = entry._read_config()
    if config["runtime_home"] != Path(runtime_home).resolve():
        raise RuntimeError("开发桥接的运行目录与本轮不一致")
    bridge = entry._bridge()
    if bridge is not None:
        if bridge.state.runtime_home.resolve() != config["runtime_home"]:
            raise RuntimeError("该窗口正在运行其他环境的桥接，拒绝切换")
    if ("ansa_mcp_bridge.ui.native_panel" in sys.modules
            and getattr(sys, "_verify_dev_panel_sha", None) != panel_sha):
        raise RuntimeError("已加载的原生面板无法与当前源码对齐，请关闭开发窗口后重开")

    if bridge is not None:
        loaded = getattr(bridge, "_verify_dev_sources", None)
        if loaded == bridge_sha and not bridge.closed and not bridge.state.stopped.is_set():
            action = "reused"
        else:
            try:
                entry._require_idle(bridge)
            except RuntimeError as exc:
                return {"action": "waiting", "reason": str(exc)}
            bridge.close()
            if not bridge.closed:
                raise RuntimeError("旧桥接尚未关闭，请在开发窗口关闭控制面板后重试")
            action = "reloaded"
    else:
        action = "started"
    if action != "reused":
        sys.pycache_prefix = str(Path(entry_path).parent / bridge_sha)
        bridge = entry._reload_after_close()
        bridge._verify_dev_sources = bridge_sha
        sys._verify_dev_panel_sha = panel_sha
    observed = bridge.state.probe()
    return {**bridge.state.identity(), "action": action, "deck": observed["deck"], "main_thread": observed["main_thread"]}


class VerifyHarness(McpHarness):
    def __init__(self, client, report, run_dir):
        super().__init__(client, report, run_dir)
        self.receipt = run_dir / "report.json"

    def record(self):
        write_json(self.receipt, self.report)

    async def task(self, name, fields, *, expected="succeeded", operation_id=None, timeout_seconds=300):
        if fields.keys() & {"operation_id", "expected_target", "expected_model"}:
            raise ValueError("校核用例的任务身份由 verify-dev 提供")
        operation_id = operation_id or "verify-dev-" + uuid.uuid4().hex
        task = {"tool": name, "operation_id": operation_id, "status": "submitting", "expected": expected}
        self.report["tasks"].append(task)
        self.record()
        submitted = await self.call(name, {
            **fields, "operation_id": operation_id, "expected_target": self.target, "expected_model": self.model,
        }, allow_error=True)
        task.update(task_id=submitted.get("task_id"), status=submitted["status"], error=submitted.get("error"))
        self.record()
        if not task["task_id"]:
            raise RuntimeError(f"{name} 未返回任务 ID，请按原操作 ID 查询：{operation_id}")
        completed = await self.wait_task(task["task_id"], expected=None, timeout_seconds=timeout_seconds)
        task.update(status=completed["status"], error=completed.get("error"))
        self.record()
        if task["status"] != expected:
            raise RuntimeError(f"{name} 预期 {expected}，实际 {task['status']}：{task['error']}")
        return submitted, completed


def load_case(path):
    if path is None:
        async def smoke(harness):
            await harness.direct_result("ansa_entity_count", {"entity_type": "ANSAPART"})
        return smoke
    spec = importlib.util.spec_from_file_location("_verify_dev_case", path)
    if spec is None or spec.loader is None:
        raise ValueError("--case 必须指向可信的本地 Python 校核脚本")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not asyncio.iscoroutinefunction(getattr(module, "run", None)):
        raise ValueError("校核脚本必须定义 async def run(harness)")
    return module.run


async def check_previous(window, harness, acknowledge):
    previous = window.get("last_case")
    if previous is None:
        return
    receipt = Path(previous).resolve()
    if receipt.parent.parent != harness.run_dir.parent.resolve():
        raise RuntimeError("上轮回执不在当前开发槽位内")
    report = json.loads(receipt.read_bytes())
    if report["ok"] or not report["tasks"]:
        return
    recovered = []
    confirmed = True
    terminal = {"succeeded", "failed", "cancelled", "expired"}
    for task in report["tasks"]:
        result = await harness.call("ansa_task_query", {"operation_id": task["operation_id"]}, allow_error=True)
        recovered.append({key: result.get(key) for key in ("operation_id", "task_id", "status", "error")})
        known_id = task.get("task_id")
        absent = known_id is None and (result.get("error") or {}).get("code") == "TASK_NOT_FOUND"
        same_task = result.get("operation_id") == task["operation_id"] and bool(result.get("task_id"))
        if known_id is not None:
            same_task = same_task and result["task_id"] == known_id
        confirmed &= absent or (same_task and result["status"] in terminal)
    harness.report["previous_tasks"] = recovered
    harness.record()
    if not confirmed:
        raise RuntimeError("上轮操作仍待确认，请查看本轮回执中的原操作查询结果")
    if not acknowledge:
        raise RuntimeError("已查询上轮原操作。核对回执和模型后，使用 --acknowledge-previous 继续")


async def verify(args, state_file, home, runtime, window, fixture, entry, report, run_dir, case):
    helper, _, _ = runtime
    port = window["launch"]["port"]
    mode_args = [] if args.shared else ["--direct-backend"]
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "ansa_mcp_plugin", "--runtime-home", str(home), *mode_args],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONPYCACHEPREFIX": str(run_dir / "cache")},
    )
    with (run_dir / "mcp.log").open("w", encoding="utf-8") as log:
        async with stdio_client(params, errlog=log) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                harness = VerifyHarness(client, report, run_dir)
                deadline = time.monotonic() + 20
                while True:
                    status = await harness.call("ansa_connection_status", allow_error=True)
                    if status["ok"]:
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"MCP 后端未就绪：{status.get('error')}")
                    await asyncio.sleep(0.25)
                data = status["data"]
                await check_previous(window, harness, args.acknowledge_previous)
                if data["dispatch_blocked"] or data["tasks"]:
                    raise RuntimeError("开发后端还有未决任务，请用原 operation_id 或 task_id 核对结果")
                identity = window["identity"]
                if any((item["pid"], item["process_start"]) != (identity["pid"], identity["process_start"])
                       for item in data["instances"]):
                    raise RuntimeError("开发运行目录中发现其他 ANSA 窗口，拒绝切换")
                if not same_process_alive(identity["pid"], identity["process_start"]):
                    raise RuntimeError("开发窗口已退出")
                fingerprints = bridge_sources()
                shutil.copyfile(ROOT / "packaging/ansa/AnsaMcpPluginDev.py", entry)
                if bridge_sources() != fingerprints:
                    raise RuntimeError("桥接源码在准备期间变化，请重新发起校核")
                reload_deadline = time.monotonic() + 5
                while True:
                    bridge = helper.rpc(port, prepare_bridge, identity, str(fixture), str(entry),
                                        str(home), *fingerprints)
                    if bridge["action"] != "waiting":
                        break
                    if time.monotonic() >= reload_deadline:
                        raise RuntimeError(bridge["reason"])
                    await asyncio.sleep(0.25)
                if (bridge["pid"], bridge["process_start"], bridge["main_thread"]) != (
                    identity["pid"], identity["process_start"], True
                ):
                    raise RuntimeError("桥接身份与独立开发窗口不一致")
                report.update(bridge=bridge, bridge_sha256=fingerprints[0], backend_id=data["backend_id"])
                harness.record()
                snapshot = await _bind_for_run(harness, bridge, helper, helper, port, gui_only=True)
                if (harness.target["backend_id"] != data["backend_id"]
                        or snapshot["session_id"] != bridge["session_id"]
                        or snapshot["process_start"] != identity["process_start"]
                        or snapshot["deck"] != bridge["deck"]
                        or Path(snapshot["model"]["database"]).resolve() != fixture):
                    raise RuntimeError("MCP 回读的后端、会话或模型与开发夹具不一致")
                if bridge_sources() != fingerprints:
                    raise RuntimeError("桥接源码在加载期间变化，请重新发起校核")
                report["snapshot"] = snapshot
                harness.record()
                window["last_case"] = str(harness.receipt)
                write_json(state_file, window)
                await case(harness)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, help="首次启动使用的 .ansa 夹具，只打开副本")
    parser.add_argument("--case", type=Path, help="可信 Python 文件，包含 async def run(harness)")
    parser.add_argument("--slot", default="default", help="开发窗口名称，默认 default")
    parser.add_argument("--ansa-root", type=Path, help="包含 ansa64.bat 的安装目录")
    parser.add_argument("--shared", action="store_true", help="本轮验证共享后端，开始前正常停止该开发槽位的旧后端")
    parser.add_argument("--acknowledge-previous", action="store_true", help="已核对失败轮次的原操作结果和模型")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", args.slot):
        parser.error("--slot 必须为 1 至 32 个英文字母、数字、下划线或连字符，首位为字母或数字")

    name = args.slot.lower()
    workspace_id = hashlib.sha256(os.path.normcase(str(ROOT)).encode()).hexdigest()[:16]
    home = Path.home() / "ANSA-MCP-Plugin-Runtime" / f"verify-dev-{workspace_id}-{name}"
    ensure_safe_parent(home)
    ensure_private_directory(home)
    lock = home / "verify-dev.lock"
    if lock.exists():
        verify_private_path(lock)
    with closing(BackendLock(lock)):
        run_slot(args, home, name)


def run_slot(args, home, name):
    import ansa_runtime_helpers as helper
    import grpc

    slot = ROOT / "runtime" / "verification" / "verify-dev" / name
    fixture = slot / "fixture.ansa"
    if slot.resolve() != slot or fixture.resolve() != fixture:
        raise ValueError("开发槽位和夹具副本必须位于工作区的校核目录内")
    slot.mkdir(parents=True, exist_ok=True)
    state_file = home / "verify-dev-window.json"
    if state_file.exists():
        verify_private_path(state_file)
    window = json.loads(state_file.read_bytes()) if state_file.exists() else {}
    incoming = args.fixture.resolve(strict=True) if args.fixture is not None else None
    if window and incoming and incoming != Path(window["input"]):
        raise ValueError("该开发窗口已绑定另一份输入，请指定新的 --slot")
    if not window:
        if incoming is None or not incoming.is_file() or incoming.suffix.lower() != ".ansa":
            raise ValueError("第一次运行须提供可用的 --fixture <模型.ansa>")
        if incoming.stat().st_size == 0 or fixture.exists():
            raise ValueError("输入夹具为空或该槽位已有未登记的副本，请使用新的 --slot")
        temporary = slot / ("fixture-" + uuid.uuid4().hex + ".tmp")
        with incoming.open("rb") as source, temporary.open("xb") as target:
            shutil.copyfileobj(source, target)
        temporary.rename(fixture)
        window = {"input": str(incoming)}
        write_json(state_file, window)
    if not fixture.is_file() or fixture.stat().st_size == 0:
        raise ValueError(f"开发夹具副本不可用：{fixture}")
    original = Path(window["input"])
    if original.is_file() and fixture.samefile(original):
        raise ValueError("开发夹具副本与原始输入指向同一个文件")
    case = load_case(args.case)

    run_dir = slot / ("run-" + uuid.uuid4().hex)
    run_dir.mkdir()
    bridge_entry = run_dir / "AnsaMcpPluginDev.py"
    report = {"ok": False, "runtime_home": str(home), "fixture": str(fixture), "mode": "shared" if args.shared else "direct",
              "case": str(args.case) if args.case else "smoke", "tasks": []}
    receipt = run_dir / "report.json"
    print(f"验收回执：{receipt}", flush=True)
    try:
        previous = window.get("identity")
        launch = window.get("launch")
        if previous:
            present = same_process_alive(previous["pid"], previous["process_start"])
        else:
            present = launch is not None and launch_still_present(launch)
        if not present:
            ansa_root = args.ansa_root or Path.home() / "AppData/Local/Apps/BETA_CAE_Systems/ansa_2026.1.0"
            window.pop("identity", None)
            window["launch"] = launch_window(slot, _ansa_root(ansa_root) / "ansa64.bat", fixture)
            write_json(state_file, window)
            start_window(window["launch"])
        report["launch_directory"] = window["launch"]["directory"]
        runtime = (helper, grpc, _bounded_grpc(grpc, helper.DeadlineInterceptor))
        window["identity"] = identify_window(runtime, window["launch"], window.get("identity"))
        write_json(state_file, window)
        report["identity"] = window["identity"]
        write_json(run_dir / "development.json", {"runtime_home": str(home), "source_root": str(ROOT)})
        if args.shared:
            shutdown_existing(home)
        asyncio.run(verify(args, state_file, home, runtime, window, fixture, bridge_entry, report, run_dir, case))
        if args.shared:
            shutdown_existing(home)
        report["ok"] = True
    except Exception as exc:
        report["error"] = error_message(exc)
        raise
    finally:
        write_json(receipt, report)
    print(f"验收通过，ANSA PID {report['identity']['pid']}，桥接 {report['bridge']['action']}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, ExceptionGroup) as exc:
        sys.exit(error_message(exc))
