"""Module dependency rules (architecture.md section 4, ADR-001).

Every top-level unit of `threx` may import only the units listed for it. A unit not
in the table fails the test, and dynamic imports are forbidden because they would
bypass this check.
"""

import ast
from pathlib import Path

import pytest

import threx

PACKAGE_ROOT = Path(threx.__file__).parent

# Shared infrastructure every module may use. `persistence` and `identity` have
# their own, narrower rules below.
_BASE = {"core", "identity", "persistence"}
_DOMAIN = {"sources", "ingestion", "entities", "evidence", "graph", "investigations"}

ALLOWED: dict[str, set[str]] = {
    "threx": set(),  # the package's own __init__
    "core": set(),
    "persistence": {"core"},
    "identity": {"core", "persistence"},
    "sources": _BASE,
    "evidence": _BASE,
    "entities": _BASE | {"evidence"},
    "ingestion": _BASE | {"sources", "entities", "evidence"},
    "graph": _BASE | {"entities", "evidence"},
    "investigations": _BASE | {"entities", "evidence", "graph"},
    "api": _BASE | _DOMAIN,
    "main": _BASE | _DOMAIN | {"api"},
}

DYNAMIC_IMPORTS = {"__import__", "import_module"}


def unit_of(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    if rel.parts == ("__init__.py",):
        return "threx"
    return rel.parts[0].removesuffix(".py")


def _module_name(path: Path, root: Path) -> list[str]:
    parts = ["threx", *path.relative_to(root).with_suffix("").parts]
    return parts[:-1] if parts[-1] == "__init__" else parts


def imported_units(path: Path, root: Path) -> tuple[set[str], list[str]]:
    """THREX units imported by a file, and any dynamic-import calls it makes."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _module_name(path, root)
    if path.name != "__init__.py":
        package = package[:-1]

    units: set[str] = set()
    dynamic: list[str] = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)]
                module = [*base, *(node.module.split(".") if node.module else [])]
                if len(module) == 1:  # `from .. import x` at the package root
                    names = [f"threx.{alias.name}" for alias in node.names]
                else:
                    names = [".".join(module)]
            elif node.module:
                names = [node.module]
                if node.module == "threx":
                    names = [f"threx.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name in DYNAMIC_IMPORTS:
                dynamic.append(f"{path.name}:{node.lineno} {name}()")
        for name in names:
            parts = name.split(".")
            if parts[0] == "threx" and len(parts) > 1:
                units.add(parts[1])
    return units, dynamic


def violations(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted(root.rglob("*.py")):
        unit = unit_of(path, root)
        rel = path.relative_to(root)
        if unit not in ALLOWED:
            problems.append(f"{rel}: unit '{unit}' is not in the dependency table")
            continue
        units, dynamic = imported_units(path, root)
        problems += [f"{rel}: dynamic import {call}" for call in dynamic]
        for target in sorted(units - {unit}):
            if target not in ALLOWED[unit]:
                problems.append(f"{rel}: '{unit}' must not import '{target}'")
    return problems


def test_threx_follows_the_dependency_rules():
    assert violations(PACKAGE_ROOT) == []


# The checker itself must catch violations, or the test above passes vacuously.


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.mark.parametrize(
    ("rel", "body", "expected"),
    [
        (
            "evidence/x.py",
            "from threx.entities import y\n",
            "'evidence' must not import 'entities'",
        ),
        ("evidence/x.py", "import threx.entities.y\n", "'evidence' must not import 'entities'"),
        ("evidence/x.py", "from ..entities import y\n", "'evidence' must not import 'entities'"),
        ("evidence/x.py", "from threx import entities\n", "'evidence' must not import 'entities'"),
        ("graph/x.py", "from threx.ingestion import csv\n", "'graph' must not import 'ingestion'"),
        ("persistence/x.py", "from threx.identity import a\n", "must not import 'identity'"),
        ("identity/x.py", "from threx.sources import a\n", "must not import 'sources'"),
        ("core/x.py", "from threx.persistence import db\n", "'core' must not import"),
        ("api/x.py", "from threx.main import app\n", "'api' must not import 'main'"),
        ("sources/x.py", "from threx.api import v1\n", "'sources' must not import 'api'"),
        ("sources/x.py", "import importlib\nimportlib.import_module('x')\n", "dynamic import"),
        ("sources/x.py", "__import__('threx.graph')\n", "dynamic import"),
        ("newthing/x.py", "", "'newthing' is not in the dependency table"),
    ],
)
def test_checker_catches_violations(tmp_path: Path, rel: str, body: str, expected: str):
    _write(tmp_path, rel, body)
    found = violations(tmp_path)
    assert any(expected in v for v in found), found


def test_checker_allows_permitted_imports(tmp_path: Path):
    _write(tmp_path, "entities/x.py", "from threx.evidence import a\nfrom . import b\n")
    _write(tmp_path, "investigations/x.py", "from threx.graph import n\n")
    _write(tmp_path, "main.py", "from threx.api.v1 import health\n")
    assert violations(tmp_path) == []
