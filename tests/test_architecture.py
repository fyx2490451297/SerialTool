"""Keep rendering dependencies out of the data path."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src" / "serialtool"


def imports(path):
    package = ".".join(path.parent.relative_to(ROOT.parent).parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            for name in node.names:
                yield f"{base}.{name.name}"


@pytest.mark.parametrize("layer", ["core", "services", "controllers"])
def test_import_direction(layer):
    forbidden = ["serialtool.ui", "PyQt6.QtWidgets", "PyQt6.QtGui"]
    if layer != "controllers":
        forbidden.append("serialtool.controllers")
    if layer == "core":
        forbidden.extend(["PyQt6", "serialtool.services"])
    violations = [
        (path.relative_to(ROOT), module)
        for path in (ROOT / layer).rglob("*.py")
        for module in imports(path)
        if any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden)
    ]
    assert not violations
