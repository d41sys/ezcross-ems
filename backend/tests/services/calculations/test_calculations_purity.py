"""AST-based architectural purity guard for backend/app/services/calculations/.

Enforces the non-negotiable AGENTS.md constraint that every module under
``backend/app/services/calculations/`` contains pure calculation functions
with zero runtime imports of DB, ORM, repository, task-queue, HTTP client,
or web framework modules.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

CALCULATIONS_DIR = (
    Path(__file__).resolve().parents[3] / "app" / "services" / "calculations"
)

FORBIDDEN_IMPORT_PREFIXES: tuple[str, ...] = (
    "sqlalchemy",
    "asyncpg",
    "redis",
    "celery",
    "app.core.database",
    "app.models",
    "app.repositories",
    "httpx",
    "requests",
    "aiohttp",
    "urllib.request",
    "fastapi",
)


def _is_type_checking_guard(test: ast.expr) -> bool:
    """Return True when an ``if`` test is ``TYPE_CHECKING`` or ``typing.TYPE_CHECKING``."""
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    ):
        return True
    return False


def _matches_forbidden(module_name: str) -> str | None:
    """Return the matched forbidden prefix if ``module_name`` is disallowed."""
    for prefix in FORBIDDEN_IMPORT_PREFIXES:
        if module_name == prefix or module_name.startswith(f"{prefix}."):
            return prefix
    return None


class _RuntimeImportVisitor(ast.NodeVisitor):
    """Collect runtime imports outside ``if TYPE_CHECKING:`` blocks."""

    def __init__(self) -> None:
        self.violations: list[tuple[int, str, str]] = []

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking_guard(node.test):
            # TYPE_CHECKING body is ignored at runtime, but an ``else`` branch executes.
            for stmt in node.orelse:
                self.visit(stmt)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            matched = _matches_forbidden(alias.name)
            if matched is not None:
                self.violations.append((node.lineno, alias.name, matched))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if module:
            matched = _matches_forbidden(module)
            if matched is not None:
                self.violations.append((node.lineno, module, matched))
                return
            for alias in node.names:
                qualified = f"{module}.{alias.name}"
                matched_sub = _matches_forbidden(qualified)
                if matched_sub is not None:
                    self.violations.append((node.lineno, qualified, matched_sub))


def find_forbidden_runtime_imports(
    source: str, filename: str = "<string>"
) -> list[str]:
    """Parse Python source and return human-readable forbidden-import diagnostics."""
    tree = ast.parse(source, filename=filename)
    visitor = _RuntimeImportVisitor()
    visitor.visit(tree)
    return [
        f"{filename}:{lineno}: forbidden runtime import '{imp}' (matches '{prefix}')"
        for lineno, imp, prefix in visitor.violations
    ]


CALCULATION_FILES = sorted(CALCULATIONS_DIR.rglob("*.py"))


def test_calculation_modules_discovered() -> None:
    """Sanity check that the purity guard actually scans calculation files."""
    assert CALCULATIONS_DIR.is_dir()
    assert len(CALCULATION_FILES) >= 15


@pytest.mark.parametrize(
    "module_path",
    CALCULATION_FILES,
    ids=[str(p.relative_to(CALCULATIONS_DIR)) for p in CALCULATION_FILES],
)
def test_calculation_module_has_no_forbidden_runtime_imports(
    module_path: Path,
) -> None:
    """Every module in services/calculations/ must remain free of impure imports."""
    source = module_path.read_text(encoding="utf-8")
    violations = find_forbidden_runtime_imports(
        source,
        filename=str(module_path.relative_to(CALCULATIONS_DIR)),
    )
    assert violations == [], "Purity violations found:\n" + "\n".join(violations)


class TestPurityGuardMeta:
    """Meta-tests proving the AST purity checker catches real violations."""

    @pytest.mark.parametrize(
        "snippet",
        [
            "import sqlalchemy\n",
            "import sqlalchemy.ext.asyncio as sa_async\n",
            "import asyncpg\n",
            "import redis\n",
            "import celery\n",
            "import httpx\n",
            "import requests\n",
            "import aiohttp\n",
            "import urllib.request\n",
            "import fastapi\n",
        ],
    )
    def test_catches_direct_forbidden_imports(self, snippet: str) -> None:
        violations = find_forbidden_runtime_imports(snippet, "synthetic.py")
        assert len(violations) == 1

    @pytest.mark.parametrize(
        "snippet",
        [
            "from app.repositories.foo import bar\n",
            "from app.models.project import Project\n",
            "from app.core.database import get_db\n",
            "from app.core import database\n",
            "from app import models\n",
            "from app import repositories\n",
            "from urllib import request\n",
            "from fastapi import HTTPException\n",
            "def f():\n    import requests\n    return requests\n",
        ],
    )
    def test_catches_from_and_nested_forbidden_imports(self, snippet: str) -> None:
        violations = find_forbidden_runtime_imports(snippet, "synthetic.py")
        assert len(violations) == 1

    def test_allows_type_checking_guarded_imports(self) -> None:
        source = (
            "from __future__ import annotations\n"
            "import typing\n"
            "from typing import TYPE_CHECKING\n"
            "\n"
            "if TYPE_CHECKING:\n"
            "    import sqlalchemy\n"
            "    from app.models.site import Site\n"
            "    from app.repositories.site_repo import SiteRepo\n"
            "\n"
            "if typing.TYPE_CHECKING:\n"
            "    from app.core.database import AsyncSession\n"
        )
        assert find_forbidden_runtime_imports(source, "typed.py") == []

    def test_catches_forbidden_import_in_type_checking_else_branch(self) -> None:
        source = (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    from app.models.site import Site\n"
            "else:\n"
            "    import httpx\n"
        )
        violations = find_forbidden_runtime_imports(source, "else_branch.py")
        assert len(violations) == 1
        assert "httpx" in violations[0]

    def test_allows_pure_calculation_imports(self) -> None:
        source = (
            "from __future__ import annotations\n"
            "import datetime\n"
            "import math\n"
            "from dataclasses import dataclass\n"
            "import numpy as np\n"
            "from app.services.calculations.costs import calculate_npv\n"
        )
        assert find_forbidden_runtime_imports(source, "pure.py") == []
