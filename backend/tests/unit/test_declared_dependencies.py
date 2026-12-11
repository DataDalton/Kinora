"""Third-party packages imported anywhere in the backend are declared in pyproject.toml and locked as direct dependencies."""

import ast
import importlib.metadata
import re
import sys
import tomllib
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
APP = BACKEND / "app"
DISCOVERY = APP / "services" / "discovery"


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def declaredDistributions() -> set:
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return {normalize(re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0]) for spec in project["dependencies"]}


def importedTopModules(folder: Path) -> dict:
    """Top level module names imported anywhere under the folder, each with a file that imports it."""
    found = {}
    for path in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                found.setdefault(name.split(".")[0], path.name)
    return found


def undeclaredImports(folder: Path) -> list:
    declared = declaredDistributions()
    owners = importlib.metadata.packages_distributions()
    undeclared = []
    for module, fileName in sorted(importedTopModules(folder).items()):
        if module in sys.stdlib_module_names or module == "app":
            continue
        distributions = {normalize(name) for name in owners.get(module, [])}
        if not distributions & declared:
            undeclared.append(f"{module} in {fileName}")
    return undeclared


def lockedDirectDependencies() -> set:
    lock = tomllib.loads((BACKEND / "uv.lock").read_text(encoding="utf-8"))
    backend = next(package for package in lock["package"] if package["name"] == "kinora-backend")
    return {normalize(dependency["name"]) for dependency in backend["dependencies"]}


def test_discovery_imports_only_declared_packages():
    assert undeclaredImports(DISCOVERY) == []


def test_backend_imports_only_declared_packages():
    assert undeclaredImports(APP) == []


def test_every_declared_package_is_locked_as_a_direct_dependency():
    assert declaredDistributions() - lockedDirectDependencies() == set()


def test_pysubs2_is_a_direct_locked_dependency():
    assert "pysubs2" in declaredDistributions()
    assert "pysubs2" in lockedDirectDependencies()
