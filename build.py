"""Build the standalone Windows SerialTool executable via PyInstaller."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def resolve_python() -> str:
    for candidate in (
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def is_serialtool_running() -> bool:
    if os.name != "nt":
        return False
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq SerialTool.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "SerialTool.exe" in result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build dist/SerialTool.exe with PyInstaller.")
    parser.add_argument(
        "--with-tests",
        action="store_true",
        help="Run test.py before building the executable",
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="Do not pass --clean to PyInstaller",
    )
    args = parser.parse_args(argv)

    python = resolve_python()

    if args.with_tests:
        test_result = subprocess.run([python, str(ROOT / "test.py")], cwd=ROOT)
        if test_result.returncode != 0:
            return test_result.returncode

    if is_serialtool_running():
        print(
            "Error: SerialTool.exe is currently running. Close it first, then re-run.",
            file=sys.stderr,
        )
        return 1

    cmd = [python, "-m", "PyInstaller", "--noconfirm"]
    if not args.no_clean:
        cmd.append("--clean")
    cmd.append(str(ROOT / "SerialTool.spec"))

    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        return result.returncode

    output = ROOT / "dist" / ("SerialTool.exe" if os.name == "nt" else "SerialTool")
    print(f"Done: {output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
