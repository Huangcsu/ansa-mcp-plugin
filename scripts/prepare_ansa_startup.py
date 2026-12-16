"""Generate a standalone ANSA TRANSL hook without replacing user startup files."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ansa_mcp_plugin.backend.instances import startup_script
from ansa_mcp_shared.security import verify_runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-home", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.runtime_home.resolve(strict=True)
    verify_runtime(root)
    if args.output.suffix.lower() != ".py":
        parser.error("Choose a new .py file")
    script = startup_script(root)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(script)
    print(args.output.resolve())


if __name__ == "__main__":
    main()
