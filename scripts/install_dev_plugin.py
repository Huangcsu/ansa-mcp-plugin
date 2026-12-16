"""安装本机源码调试入口；独立注册到 ANSA Plugins，不自动启动桥接。"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


NAMES = ("AnsaMcpPluginDev.ppl", "AnsaMcpPluginDev.py", "AnsaMcpPluginDev.svg")


def _paths(version_id):
    if version_id != "26.10.000":
        raise ValueError("开发入口当前只验收 ANSA 2026.1.0 / 26.10.000")
    profile = Path.home().resolve() / ".BETA" / ("version_" + version_id) / "ANSA"
    return profile, profile / "plugins/AnsaMcpPluginDev"


def _configured_path(entry, config, key):
    value = config.get(key) if isinstance(config, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("开发配置缺少有效路径：" + key)
    return (entry / Path(os.path.expandvars(value.strip())).expanduser()).resolve()


def _runtime(entry, requested):
    config = entry / "development.json"
    if requested is not None:
        home = Path(requested).expanduser().resolve()
    elif config.exists():
        home = _configured_path(entry, json.loads(config.read_text(encoding="utf-8")), "runtime_home")
    else:
        home = (Path.home() / "ANSA-MCP-Plugin-Runtime/development").resolve()
    home.relative_to(Path.home().resolve())
    return home


def check_install(version_id, runtime_home=None):
    """只核对磁盘入口与配置，不创建目录、启动服务或改写 GUI。"""
    from ansa_mcp_shared import COMPONENT_REVISION
    profile, entry = _paths(version_id)
    descriptor = entry.parent / NAMES[0]
    installed = (descriptor, entry / NAMES[1], entry / NAMES[2])
    config = json.loads((entry / "development.json").read_text(encoding="utf-8"))
    gui = ET.parse(profile / "profiles/default/gui/ANSA.xml")
    registrations = [node.get("loaded") for node in gui.iter("plugin")
                     if node.get("name") == descriptor.as_posix()]
    home = _runtime(entry, runtime_home)
    checks = {p.name: p.is_file() and p.read_bytes() == (ROOT / "packaging/ansa" / p.name).read_bytes()
              for p in installed}
    checks.update(source_root=_configured_path(entry, config, "source_root") == ROOT,
                  runtime_home=_configured_path(entry, config, "runtime_home") == home and home.is_dir(),
                  enabled=registrations == ["1"])
    return {"ok": all(checks.values()), "checks": checks, "runtime_home": str(home),
            "source_revision": COMPONENT_REVISION, "python": sys.executable}


def install(version_id, runtime_home=None, enable=False):
    profile, entry_dir = _paths(version_id)
    home = _runtime(entry_dir, runtime_home)
    from ansa_mcp_plugin.backend.service import Service
    Service(home).close()  # 初始化并核验私有运行目录、令牌及 SQLite，不启动常驻服务。

    gui = profile / "profiles/default/gui/ANSA.xml"
    if not gui.is_file():
        raise FileNotFoundError("找不到当前 default ANSA GUI 配置：" + str(gui))
    original = gui.read_bytes()
    ET.fromstring(original)
    source = ROOT / "packaging/ansa"
    names = NAMES
    for name in names:
        if not (source / name).is_file():
            raise FileNotFoundError(source / name)

    destination = profile / "plugins"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_dir = profile / ("ansa-mcp-plugin-backup-" + stamp)
    backup_dir.mkdir(parents=True)
    shutil.copy2(gui, backup_dir / "ANSA.xml")
    descriptor = destination / names[0]
    if descriptor.exists():
        shutil.copy2(descriptor, backup_dir / descriptor.name)
    if entry_dir.exists():
        shutil.copytree(entry_dir, backup_dir / "AnsaMcpPluginDev")
    entry_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / names[0], descriptor)
    for name in names[1:]:
        shutil.copy2(source / name, entry_dir / name)
    (entry_dir / "development.json").write_text(json.dumps({
        "mode": "local_source_development", "source_root": str(ROOT), "runtime_home": str(home),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 只添加自身登记，不重写整个 XML，也不改变其他插件或启动脚本。
    text = original.decode("utf-8")
    loaded = "1" if enable else "0"
    registration = '   <plugin name="' + descriptor.as_posix() + '" loaded="' + loaded + '" addedFrom="3" />'
    if descriptor.as_posix() not in text:
        end = "  </Script_Plugins>"
        if text.count(end) != 1:
            raise ValueError("ANSA XML Script_Plugins 结构不符，未修改配置")
        newline = "\r\n" if b"\r\n" in original else "\n"
        text = text.replace(end, registration + newline + end, 1)
    else:
        pattern = r'(<plugin\s+name="' + re.escape(descriptor.as_posix()) + r'"\s+loaded=")[01](")'
        text, changed = re.subn(pattern, lambda match: match.group(1) + loaded + match.group(2), text)
        if changed != 1:
            raise ValueError("已有开发入口登记结构不符，未修改配置")
    updated = text.encode("utf-8")
    parsed = ET.fromstring(updated)
    found = [item for item in parsed.iter("plugin") if item.get("name") == descriptor.as_posix()]
    if len(found) != 1 or found[0].get("loaded") != loaded:
        raise ValueError("开发入口登记验证失败")
    temp = gui.with_name("ANSA.xml.ansa-mcp-plugin.tmp")
    temp.write_bytes(updated)
    temp.replace(gui)
    result = {"descriptor": str(descriptor), "entry": str(entry_dir / names[1]),
              "runtime_home": str(home), "source_root": str(ROOT), "backup": str(backup_dir),
              "registration_enabled": enable, "restart_required": True}
    evidence = ROOT / "runtime/verification" / ("native-dev-install-" + stamp + ".json")
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version-id", default="26.10.000")
    parser.add_argument("--runtime-home", help="升级时默认保留现有运行目录，首次安装默认使用 development")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true", help="启用已经完成原生验收的开发入口")
    mode.add_argument("--check", action="store_true", help="只读核对开发入口、源码路径、运行目录和启用状态")
    args = parser.parse_args()
    if args.check:
        try:
            result = check_install(args.version_id, args.runtime_home)
        except (OSError, ValueError, ET.ParseError) as exc:
            result = {"ok": False, "error": str(exc)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result["ok"] else 1)
    print(json.dumps(install(args.version_id, args.runtime_home, enable=args.enable), ensure_ascii=False, indent=2))
