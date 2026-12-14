"""One-click runner for SerialTool lint, unit tests, and GUI smoke test."""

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


def resolve_ruff() -> list[str]:
    for candidate in (
        ROOT / ".venv" / "Scripts" / "ruff.exe",
        ROOT / ".venv" / "bin" / "ruff",
    ):
        if candidate.is_file():
            return [str(candidate)]
    return [resolve_python(), "-m", "ruff"]


def run_step(title: str, cmd: list[str]) -> None:
    print(f"==> {title}", flush=True)
    env = os.environ.copy()
    # Exercise this checkout even if another version was installed globally.
    paths = [str(ROOT / "src"), env.get("PYTHONPATH", "")]
    env["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
    result = subprocess.run(cmd, cwd=ROOT, env=env)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run ruff check, pytest, and GUI smoke test for SerialTool."
    )
    parser.add_argument("--skip-lint", action="store_true", help="Skip ruff check")
    parser.add_argument("--skip-gui", action="store_true", help="Skip tests/gui_smoke.py")
    parser.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="Extra arguments forwarded to pytest (prefix with -- if needed)",
    )
    args = parser.parse_args(argv)

    python = resolve_python()
    pytest_args = [arg for arg in args.pytest_args if arg != "--"]

    if not args.skip_lint:
        run_step(
            "Running ruff check...",
            [*resolve_ruff(), "check", "src", "tests", "build.py", "test.py"],
        )

    run_step("Running pytest...", [python, "-m", "pytest", *pytest_args])

    if not args.skip_gui:
        run_step("Running GUI smoke test...", [python, str(ROOT / "tests" / "gui_smoke.py")])

    print("All checks and tests passed!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
