"""AST-based architecture conformance and layer-boundary enforcement tests.

Pure-Python static analysis suite (zero database, zero runtime app imports)
enforcing the monorepo boundaries and ratchet policy recorded in
``docs/adr/0019-codebase-layer-architecture.md`` and ``docs/ARCHITECTURE.md``.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
BACKEND_DIR: Path = REPO_ROOT / "backend"
BACKEND_APP_DIR: Path = BACKEND_DIR / "app"
FRONTEND_DIR: Path = REPO_ROOT / "frontend"
DOCS_DIR: Path = REPO_ROOT / "docs"
ARCHITECTURE_DOC: Path = DOCS_DIR / "ARCHITECTURE.md"
LAYERING_ADR: Path = DOCS_DIR / "adr" / "0019-codebase-layer-architecture.md"

# Core monorepo directories that must both exist on disk and be documented in
# docs/ARCHITECTURE.md.
CORE_DOCUMENTED_DIRS: tuple[str, ...] = (
    "backend/app/api",
    "backend/app/core",
    "backend/app/models",
    "backend/app/repositories",
    "backend/app/schemas",
    "backend/app/services",
    "backend/app/services/calculations",
    "backend/app/tasks",
    "frontend/app",
    "frontend/components",
    "frontend/components/ui",
    "frontend/hooks",
    "frontend/lib",
    "frontend/lib/api",
    "frontend/stores",
    "frontend/types",
    "harness/packages/ezc-ai",
    "harness/packages/ezc-cli",
    "harness/packages/ezc-core",
    "harness/packages/ezc-harness",
    "harness/packages/ezc-server",
    "harness/packages/ezc-wire",
    "packages/ezcross-engine",
    "packages/ems-harness",
    "packages/metalearn",
    "desktop/electron",
    "docs/adr",
    "docs/architecture",
)

# Forbidden prefixes for pure calculation modules (backend/app/services/calculations/).
FORBIDDEN_CALCULATION_IMPORTS: tuple[str, ...] = (
    "sqlalchemy",
    "app.models",
    "app.repositories",
    "app.api",
    "fastapi",
    "celery",
    "httpx",
    "requests",
    "urllib.request",
)

# Frozen ratchet allowlist for full-AST (including TYPE_CHECKING) import cycles.
# Runtime imports across backend/app/ must have ZERO cycles; only this single
# pre-existing SQLAlchemy TYPE_CHECKING relationship pair is allowlisted.
ALLOWED_TYPE_CHECKING_CYCLES: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"app.models.experiment", "app.models.forecast_actual"}),
    }
)

# Frozen ratchet allowlist for legacy repositories importing Pydantic DTOs from
# app.schemas (ADR 0019 baseline debt; zero new repositories may add imports).
ALLOWED_REPOSITORY_SCHEMA_IMPORTERS: frozenset[str] = frozenset(
    {
        "backend/app/repositories/algorithm_comparison.py",
        "backend/app/repositories/dataset_repository.py",
        "backend/app/repositories/lec.py",
        "backend/app/repositories/reference_repository.py",
        "backend/app/repositories/simulation.py",
        "backend/app/repositories/strategy.py",
    }
)

CORE_LAYER_ORDER: dict[str, int] = {
    "api": 3,
    "services": 2,
    "repositories": 1,
    "models": 0,
}

_MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


@dataclass(frozen=True)
class ImportRecord:
    """Single resolved import reference extracted from a Python module's AST."""

    source_module: str
    source_path: str
    lineno: int
    target: str
    raw: str
    in_type_checking: bool


@dataclass(frozen=True)
class StarImportViolation:
    """Occurrence of ``from sqlalchemy... import *``."""

    source_path: str
    lineno: int
    raw: str


@dataclass(frozen=True)
class BackendImportIndex:
    """Parsed AST import graph for all Python modules under ``backend/app/``."""

    modules: frozenset[str]
    imports: tuple[ImportRecord, ...]
    sqlalchemy_star_imports: tuple[StarImportViolation, ...]
    runtime_edges: dict[str, frozenset[str]]
    all_edges: dict[str, frozenset[str]]


def _module_name_for_path(path: Path) -> str:
    rel = path.relative_to(BACKEND_DIR).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_type_checking_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _extract_targets(
    current_module: str,
    is_package: bool,
    node: ast.Import | ast.ImportFrom,
) -> list[tuple[str, str]]:
    """Return ``(resolved_target, raw_statement)`` tuples for an import node."""
    if isinstance(node, ast.Import):
        return [(alias.name, f"import {alias.name}") for alias in node.names]

    level = node.level
    mod = node.module or ""
    if level > 0:
        pkg_parts = (
            current_module.split(".") if is_package else current_module.split(".")[:-1]
        )
        drop = level - 1
        base = pkg_parts[: len(pkg_parts) - drop] if drop <= len(pkg_parts) else []
        full = ".".join([*base, *(mod.split(".") if mod else [])])
    else:
        full = mod

    names = ", ".join(alias.name for alias in node.names)
    raw = f"from {'.' * level}{mod} import {names}"
    targets: list[tuple[str, str]] = []
    if full:
        targets.append((full, raw))
    for alias in node.names:
        if alias.name != "*":
            candidate = f"{full}.{alias.name}" if full else alias.name
            targets.append((candidate, raw))
    return targets


def _matches_prefix(target: str, prefixes: tuple[str, ...]) -> bool:
    return any(
        target == prefix or target.startswith(f"{prefix}.") for prefix in prefixes
    )


def _match_internal_module(
    target: str,
    source_module: str,
    all_modules: frozenset[str],
) -> str | None:
    candidate = target
    while candidate:
        if candidate in all_modules and candidate != source_module:
            return candidate
        if "." not in candidate:
            return None
        candidate = candidate.rsplit(".", 1)[0]
    return None


@cache
def _load_backend_import_index() -> BackendImportIndex:
    py_files = sorted(BACKEND_APP_DIR.rglob("*.py"))
    all_modules = frozenset(_module_name_for_path(p) for p in py_files)

    all_imports: list[ImportRecord] = []
    star_violations: list[StarImportViolation] = []
    runtime_adj: dict[str, set[str]] = defaultdict(set)
    full_adj: dict[str, set[str]] = defaultdict(set)

    for path in py_files:
        mod = _module_name_for_path(path)
        is_pkg = path.name == "__init__.py"
        rel_path = path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def visit(node: ast.AST, in_tc: bool) -> None:
            if isinstance(node, ast.If) and _is_type_checking_guard(node):
                for body_stmt in node.body:
                    visit(body_stmt, True)
                for else_stmt in node.orelse:
                    visit(else_stmt, in_tc)
                return

            if isinstance(node, ast.ImportFrom):
                module_str = node.module or ""
                if any(alias.name == "*" for alias in node.names) and _matches_prefix(
                    module_str, ("sqlalchemy",)
                ):
                    star_violations.append(
                        StarImportViolation(
                            source_path=rel_path,
                            lineno=node.lineno,
                            raw=f"from {module_str} import *",
                        )
                    )

            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for target, raw in _extract_targets(mod, is_pkg, node):
                    all_imports.append(
                        ImportRecord(
                            source_module=mod,
                            source_path=rel_path,
                            lineno=node.lineno,
                            target=target,
                            raw=raw,
                            in_type_checking=in_tc,
                        )
                    )
                    matched = _match_internal_module(target, mod, all_modules)
                    if matched is not None:
                        full_adj[mod].add(matched)
                        if not in_tc:
                            runtime_adj[mod].add(matched)
                return

            for child in ast.iter_child_nodes(node):
                visit(child, in_tc)

        visit(tree, False)

    return BackendImportIndex(
        modules=all_modules,
        imports=tuple(all_imports),
        sqlalchemy_star_imports=tuple(star_violations),
        runtime_edges={m: frozenset(runtime_adj.get(m, ())) for m in all_modules},
        all_edges={m: frozenset(full_adj.get(m, ())) for m in all_modules},
    )


def _tarjan_scc(
    nodes: frozenset[str],
    edges: dict[str, frozenset[str]],
) -> list[frozenset[str]]:
    """Return strongly connected components of size > 1 using Tarjan's algorithm."""
    next_index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: list[frozenset[str]] = []

    def strongconnect(vertex: str) -> None:
        nonlocal next_index
        indices[vertex] = next_index
        lowlink[vertex] = next_index
        next_index += 1
        stack.append(vertex)
        on_stack.add(vertex)

        for neighbor in sorted(edges.get(vertex, ())):
            if neighbor not in nodes:
                continue
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[vertex] = min(lowlink[vertex], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[vertex] = min(lowlink[vertex], indices[neighbor])

        if lowlink[vertex] == indices[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            if len(component) > 1:
                cycles.append(frozenset(component))

    for vertex in sorted(nodes):
        if vertex not in indices:
            strongconnect(vertex)

    return cycles


def _find_forbidden_imports(
    source_prefix: str,
    forbidden_targets: tuple[str, ...],
    *,
    runtime_only: bool = False,
) -> list[str]:
    index = _load_backend_import_index()
    seen: set[tuple[str, int, str]] = set()
    violations: list[str] = []
    for rec in index.imports:
        if runtime_only and rec.in_type_checking:
            continue
        if not _matches_prefix(rec.source_module, (source_prefix,)):
            continue
        if _matches_prefix(rec.target, forbidden_targets):
            dedup_key = (rec.source_path, rec.lineno, rec.raw)
            if dedup_key not in seen:
                seen.add(dedup_key)
                kind = "TYPE_CHECKING" if rec.in_type_checking else "runtime"
                violations.append(f"{rec.source_path}:{rec.lineno} [{kind}] {rec.raw}")
    return sorted(violations)


def _strip_fenced_code_blocks(markdown: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def _check_markdown_relative_links(doc_path: Path) -> list[str]:
    content = _strip_fenced_code_blocks(doc_path.read_text(encoding="utf-8"))
    broken: list[str] = []
    for match in _MARKDOWN_LINK_RE.finditer(content):
        target = match.group(1).strip()
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        path_part = target.split("#", 1)[0]
        if not path_part:
            continue
        resolved = (doc_path.parent / path_part).resolve()
        if not resolved.exists():
            broken.append(
                f"{doc_path.relative_to(REPO_ROOT).as_posix()} -> {target} "
                f"(resolved: {resolved})"
            )
    return broken


# ---------------------------------------------------------------------------
# 1. Tree-to-doc alignment
# ---------------------------------------------------------------------------


def test_documented_core_directories_exist_and_match_architecture_doc() -> None:
    """Every core monorepo directory must exist on disk and appear in ARCHITECTURE.md."""
    assert ARCHITECTURE_DOC.is_file(), f"Missing {ARCHITECTURE_DOC}"
    doc_text = ARCHITECTURE_DOC.read_text(encoding="utf-8")

    missing_on_disk = [
        rel for rel in CORE_DOCUMENTED_DIRS if not (REPO_ROOT / rel).is_dir()
    ]
    assert not missing_on_disk, (
        "Documented core directories missing on disk:\n" + "\n".join(missing_on_disk)
    )

    # Every documented top-level directory segment / leaf name should be reflected
    # in docs/ARCHITECTURE.md so the doc stays in lockstep with the live tree.
    missing_from_doc: list[str] = []
    for rel in CORE_DOCUMENTED_DIRS:
        leaf = f"{Path(rel).name}/"
        if rel not in doc_text and leaf not in doc_text:
            missing_from_doc.append(rel)

    assert not missing_from_doc, (
        "Core directories not documented in docs/ARCHITECTURE.md:\n"
        + "\n".join(missing_from_doc)
    )


# ---------------------------------------------------------------------------
# 2. Backend AST layer directionality & purity enforcement
# ---------------------------------------------------------------------------


def test_models_do_not_import_upper_layers() -> None:
    violations = _find_forbidden_imports(
        "app.models",
        ("app.repositories", "app.services", "app.api"),
    )
    assert not violations, "models/ imported upper layers:\n" + "\n".join(violations)


def test_schemas_do_not_import_upper_layers() -> None:
    violations = _find_forbidden_imports(
        "app.schemas",
        ("app.repositories", "app.services", "app.api"),
    )
    assert not violations, "schemas/ imported upper layers:\n" + "\n".join(violations)


def test_repositories_do_not_import_services_or_api() -> None:
    violations = _find_forbidden_imports(
        "app.repositories",
        ("app.services", "app.api"),
    )
    assert not violations, "repositories/ imported services/ or api/:\n" + "\n".join(
        violations
    )


def test_repository_schema_imports_bounded_by_ratchet_allowlist() -> None:
    """Repositories importing app.schemas DTOs must stay within the 6-file baseline."""
    index = _load_backend_import_index()
    importers = {
        rec.source_path
        for rec in index.imports
        if _matches_prefix(rec.source_module, ("app.repositories",))
        and _matches_prefix(rec.target, ("app.schemas",))
    }
    unexpected = sorted(importers - ALLOWED_REPOSITORY_SCHEMA_IMPORTERS)
    assert not unexpected, (
        "New repositories imported app.schemas beyond ADR 0019 baseline:\n"
        + "\n".join(unexpected)
    )


def test_services_do_not_import_api() -> None:
    violations = _find_forbidden_imports("app.services", ("app.api",))
    assert not violations, "services/ imported api/:\n" + "\n".join(violations)


def test_core_and_tasks_respect_layer_boundaries() -> None:
    core_violations = _find_forbidden_imports(
        "app.core",
        ("app.services", "app.api", "app.tasks"),
    )
    task_violations = _find_forbidden_imports("app.tasks", ("app.api",))
    all_violations = [*core_violations, *task_violations]
    assert not all_violations, "core/ or tasks/ layer violations:\n" + "\n".join(
        all_violations
    )


def test_calculations_stay_pure() -> None:
    """services/calculations/ must stay free of DB, HTTP, and framework imports."""
    impure_violations = _find_forbidden_imports(
        "app.services.calculations",
        FORBIDDEN_CALCULATION_IMPORTS,
    )
    assert not impure_violations, (
        "services/calculations/ has forbidden impure imports:\n"
        + "\n".join(impure_violations)
    )

    # Also enforce zero runtime imports of non-calculation app.services.* modules.
    index = _load_backend_import_index()
    runtime_service_leaks: list[str] = []
    seen: set[tuple[str, int, str]] = set()
    for rec in index.imports:
        if rec.in_type_checking:
            continue
        if not _matches_prefix(rec.source_module, ("app.services.calculations",)):
            continue
        if _matches_prefix(rec.target, ("app.services",)) and not _matches_prefix(
            rec.target, ("app.services.calculations",)
        ):
            key = (rec.source_path, rec.lineno, rec.raw)
            if key not in seen:
                seen.add(key)
                runtime_service_leaks.append(
                    f"{rec.source_path}:{rec.lineno} {rec.raw}"
                )

    assert not runtime_service_leaks, (
        "services/calculations/ imported impure app.services.* at runtime:\n"
        + "\n".join(sorted(runtime_service_leaks))
    )


def test_no_sqlalchemy_star_imports() -> None:
    """Enforce AGENTS.md constraint: no ``from sqlalchemy import *``."""
    index = _load_backend_import_index()
    formatted = [
        f"{v.source_path}:{v.lineno} {v.raw}" for v in index.sqlalchemy_star_imports
    ]
    assert not formatted, "Forbidden SQLAlchemy star imports found:\n" + "\n".join(
        formatted
    )


# ---------------------------------------------------------------------------
# 3. Circular import freedom (Tarjan SCC)
# ---------------------------------------------------------------------------


def test_zero_runtime_circular_imports_in_backend_app() -> None:
    index = _load_backend_import_index()
    cycles = _tarjan_scc(index.modules, index.runtime_edges)
    formatted = [str(sorted(c)) for c in cycles]
    assert not formatted, "Runtime circular imports in backend/app/:\n" + "\n".join(
        formatted
    )


def test_zero_circular_imports_in_clean_backend_layers() -> None:
    """Repositories, schemas, calculations, services, and api must have 0 cycles."""
    index = _load_backend_import_index()
    failures: list[str] = []
    for prefix in (
        "app.repositories",
        "app.schemas",
        "app.services.calculations",
        "app.services",
        "app.api",
    ):
        sub_nodes = frozenset(m for m in index.modules if _matches_prefix(m, (prefix,)))
        cycles = _tarjan_scc(sub_nodes, index.all_edges)
        for cycle in cycles:
            failures.append(f"{prefix}: {sorted(cycle)}")

    assert not failures, (
        "Circular imports detected in clean backend layers:\n" + "\n".join(failures)
    )


def test_full_ast_cycles_bounded_by_ratchet_allowlist() -> None:
    """Even including TYPE_CHECKING edges, no new circular imports may be added."""
    index = _load_backend_import_index()
    cycles = set(_tarjan_scc(index.modules, index.all_edges))
    unexpected = cycles - ALLOWED_TYPE_CHECKING_CYCLES
    assert not unexpected, (
        "New circular import cycles exceed ADR 0019 ratchet allowlist:\n"
        + "\n".join(str(sorted(c)) for c in unexpected)
    )


def test_core_layer_dag_is_acyclic() -> None:
    """The collapsed layer graph over {api, services, repositories, models} is a DAG."""
    index = _load_backend_import_index()

    def core_layer(module: str) -> str | None:
        parts = module.split(".")
        if len(parts) >= 2 and parts[1] in CORE_LAYER_ORDER:
            return parts[1]
        return None

    layer_edges: dict[str, set[str]] = defaultdict(set)
    upward_edges: list[str] = []

    for src_mod, targets in index.all_edges.items():
        src_layer = core_layer(src_mod)
        if src_layer is None:
            continue
        for dst_mod in targets:
            dst_layer = core_layer(dst_mod)
            if dst_layer is None or dst_layer == src_layer:
                continue
            layer_edges[src_layer].add(dst_layer)
            if CORE_LAYER_ORDER[src_layer] < CORE_LAYER_ORDER[dst_layer]:
                upward_edges.append(
                    f"{src_mod} ({src_layer}) -> {dst_mod} ({dst_layer})"
                )

    assert not upward_edges, "Upward cross-layer edges detected:\n" + "\n".join(
        sorted(upward_edges)
    )
    frozen_layer_edges = {k: frozenset(v) for k, v in layer_edges.items()}
    layer_cycles = _tarjan_scc(frozenset(CORE_LAYER_ORDER), frozen_layer_edges)
    assert not layer_cycles, f"Cycles across core backend layers: {layer_cycles}"


# ---------------------------------------------------------------------------
# 4. Frontend & ADR structural invariants
# ---------------------------------------------------------------------------


def test_frontend_ui_primitives_and_api_client_exist() -> None:
    ui_dir = FRONTEND_DIR / "components" / "ui"
    assert ui_dir.is_dir(), "Missing frontend/components/ui/ directory"
    ui_primitives = [
        p for p in ui_dir.rglob("*") if p.is_file() and p.suffix in {".ts", ".tsx"}
    ]
    assert ui_primitives, "frontend/components/ui/ must contain shared UI primitives"

    api_dir = FRONTEND_DIR / "lib" / "api"
    assert api_dir.is_dir(), "Missing frontend/lib/api/ directory"
    assert (api_dir / "index.ts").is_file(), "Missing frontend/lib/api/index.ts barrel"
    assert (api_dir / "core.ts").is_file(), "Missing frontend/lib/api/core.ts client"
    assert (FRONTEND_DIR / ".dependency-cruiser.js").is_file(), (
        "Missing frontend/.dependency-cruiser.js circular-dependency config"
    )


def test_dashboard_routes_have_colocated_loading_files() -> None:
    """Enforce AGENTS.md rule: every dashboard page needs a colocated loading.tsx."""
    dashboard_root = FRONTEND_DIR / "app" / "(dashboard)"
    assert dashboard_root.is_dir(), "Missing frontend/app/(dashboard)/ directory"
    pages = sorted(dashboard_root.rglob("page.tsx"))
    assert pages, "Expected at least one dashboard page.tsx"

    missing = [
        page.parent.relative_to(REPO_ROOT).as_posix()
        for page in pages
        if not (page.parent / "loading.tsx").is_file()
    ]
    assert not missing, "Dashboard pages missing colocated loading.tsx:\n" + "\n".join(
        missing
    )


def test_architecture_adr_and_doc_links_resolve() -> None:
    """ADR 0019 and docs/ARCHITECTURE.md must exist with zero broken relative links."""
    assert LAYERING_ADR.is_file(), f"Missing {LAYERING_ADR}"
    assert ARCHITECTURE_DOC.is_file(), f"Missing {ARCHITECTURE_DOC}"

    broken_links = [
        *_check_markdown_relative_links(LAYERING_ADR),
        *_check_markdown_relative_links(ARCHITECTURE_DOC),
    ]
    assert not broken_links, "Broken relative Markdown links:\n" + "\n".join(
        broken_links
    )


# ---------------------------------------------------------------------------
# 5. Thin endpoint & service AST hygiene (consolidated from layer suites)
# ---------------------------------------------------------------------------

FORBIDDEN_DB_METHODS: frozenset[str] = frozenset(
    {
        "execute",
        "scalars",
        "scalar",
        "scalar_one",
        "scalar_one_or_none",
        "add",
        "add_all",
        "delete",
        "commit",
        "flush",
        "rollback",
        "refresh",
        "merge",
        "begin",
        "begin_nested",
    }
)

_UNQUALIFIED_FORBIDDEN_DB_METHODS: frozenset[str] = frozenset(
    {
        "execute",
        "scalars",
        "scalar",
        "scalar_one",
        "scalar_one_or_none",
        "add_all",
        "commit",
        "flush",
        "rollback",
        "refresh",
        "merge",
        "begin",
        "begin_nested",
    }
)

THIN_LAYER_ENDPOINTS: tuple[str, ...] = (
    "backend/app/api/v1/endpoints/agent.py",
    "backend/app/api/v1/endpoints/agent_sessions.py",
    "backend/app/api/v1/endpoints/algorithm_comparison.py",
    "backend/app/api/v1/endpoints/auth.py",
    "backend/app/api/v1/endpoints/benchmark_report.py",
    "backend/app/api/v1/endpoints/compliance.py",
    "backend/app/api/v1/endpoints/environments.py",
    "backend/app/api/v1/endpoints/explanations.py",
    "backend/app/api/v1/endpoints/rule_extraction.py",
    "backend/app/api/v1/endpoints/simulations.py",
)

NO_REPO_IMPORT_ENDPOINTS: tuple[str, ...] = (
    "backend/app/api/v1/endpoints/agent.py",
    "backend/app/api/v1/endpoints/agent_sessions.py",
    "backend/app/api/v1/endpoints/auth.py",
    "backend/app/api/v1/endpoints/benchmark_report.py",
    "backend/app/api/v1/endpoints/compliance.py",
    "backend/app/api/v1/endpoints/explanations.py",
)

NO_ORM_OR_DB_MODULE_ENDPOINTS: tuple[str, ...] = (
    "backend/app/api/v1/endpoints/agent.py",
    "backend/app/api/v1/endpoints/benchmark_report.py",
    "backend/app/api/v1/endpoints/explanations.py",
)

STRICT_UNQUALIFIED_DB_CALL_ENDPOINTS: frozenset[str] = frozenset(
    {
        "backend/app/api/v1/endpoints/algorithm_comparison.py",
        "backend/app/api/v1/endpoints/rule_extraction.py",
    }
)

NO_BROAD_EXCEPT_MODULES: tuple[str, ...] = (
    "backend/app/api/v1/endpoints/agent.py",
    "backend/app/api/v1/endpoints/algorithm_comparison.py",
    "backend/app/api/v1/endpoints/auth.py",
    "backend/app/api/v1/endpoints/benchmark_report.py",
    "backend/app/api/v1/endpoints/environments.py",
    "backend/app/api/v1/endpoints/explanations.py",
    "backend/app/api/v1/endpoints/rule_extraction.py",
    "backend/app/api/v1/endpoints/simulations.py",
    "backend/app/services/agent_endpoint_service.py",
    "backend/app/services/algorithm_comparison_endpoint_service.py",
    "backend/app/services/auth_service.py",
    "backend/app/services/benchmark_report_service.py",
    "backend/app/services/environment_endpoint_service.py",
    "backend/app/services/explanation_endpoint_service.py",
    "backend/app/services/rule_extraction_service.py",
    "backend/app/services/simulation_endpoint_service.py",
)

NO_SUPPRESSION_MODULES: tuple[str, ...] = (
    "backend/app/api/v1/endpoints/agent.py",
    "backend/app/api/v1/endpoints/benchmark_report.py",
    "backend/app/api/v1/endpoints/environments.py",
    "backend/app/api/v1/endpoints/explanations.py",
    "backend/app/api/v1/endpoints/simulations.py",
    "backend/app/services/agent_endpoint_service.py",
    "backend/app/services/benchmark_report_service.py",
    "backend/app/services/environment_endpoint_service.py",
    "backend/app/services/explanation_endpoint_service.py",
    "backend/app/services/simulation_endpoint_service.py",
)


def _is_broad_exception_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name) and handler.type.id in {
        "Exception",
        "BaseException",
    }:
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in {"Exception", "BaseException"}
            for elt in handler.type.elts
        )
    return False


@pytest.mark.parametrize(
    "rel_path",
    THIN_LAYER_ENDPOINTS,
    ids=lambda p: Path(p).name,
)
def test_thin_endpoints_have_no_sqlalchemy_or_direct_db_calls(rel_path: str) -> None:
    """Consolidated endpoints must not import SQLAlchemy or perform direct DB calls."""
    endpoint_path = REPO_ROOT / rel_path
    tree = ast.parse(
        endpoint_path.read_text(encoding="utf-8"), filename=str(endpoint_path)
    )

    sqlalchemy_imports: list[str] = []
    direct_db_calls: list[str] = []
    select_calls: list[str] = []
    strict_unqualified = rel_path in STRICT_UNQUALIFIED_DB_CALL_ENDPOINTS

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlalchemy" or alias.name.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(f"line {node.lineno}: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "sqlalchemy" or module.startswith("sqlalchemy."):
                sqlalchemy_imports.append(f"line {node.lineno}: {module}")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "select":
                select_calls.append(f"line {node.lineno}: select(...)")
            elif isinstance(func, ast.Attribute):
                if func.attr == "select":
                    select_calls.append(f"line {node.lineno}: .select(...)")
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id == "db"
                    and func.attr in FORBIDDEN_DB_METHODS
                ):
                    direct_db_calls.append(f"line {node.lineno}: db.{func.attr}(...)")
                elif func.attr in (
                    FORBIDDEN_DB_METHODS
                    if strict_unqualified
                    else _UNQUALIFIED_FORBIDDEN_DB_METHODS
                ):
                    direct_db_calls.append(f"line {node.lineno}: .{func.attr}(...)")

    assert not sqlalchemy_imports, (
        f"Forbidden SQLAlchemy imports in {rel_path}: {sqlalchemy_imports}"
    )
    assert not select_calls, f"Forbidden select() calls in {rel_path}: {select_calls}"
    assert not direct_db_calls, (
        f"Forbidden direct DB calls in {rel_path}: {direct_db_calls}"
    )


@pytest.mark.parametrize(
    "rel_path",
    NO_REPO_IMPORT_ENDPOINTS,
    ids=lambda p: Path(p).name,
)
def test_thin_endpoints_do_not_import_repositories(rel_path: str) -> None:
    """Thin endpoints must delegate through services rather than importing repositories."""
    endpoint_path = REPO_ROOT / rel_path
    tree = ast.parse(
        endpoint_path.read_text(encoding="utf-8"), filename=str(endpoint_path)
    )

    repo_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "app.repositories" or alias.name.startswith(
                    "app.repositories."
                ):
                    repo_imports.append(f"line {node.lineno}: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "app.repositories" or module.startswith("app.repositories."):
                repo_imports.append(f"line {node.lineno}: {module}")

    assert not repo_imports, (
        f"Forbidden repository imports in {rel_path}: {repo_imports}"
    )


@pytest.mark.parametrize(
    "rel_path",
    NO_ORM_OR_DB_MODULE_ENDPOINTS,
    ids=lambda p: Path(p).name,
)
def test_thin_endpoints_do_not_import_domain_orm_or_database_module(
    rel_path: str,
) -> None:
    """Adapter endpoints must not import app.core.database or non-User ORM models."""
    endpoint_path = REPO_ROOT / rel_path
    tree = ast.parse(
        endpoint_path.read_text(encoding="utf-8"), filename=str(endpoint_path)
    )

    forbidden_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "app.core.database":
                forbidden_imports.append(f"line {node.lineno}: {module}")
            if module.startswith("app.models.") and module != "app.models.user":
                forbidden_imports.append(f"line {node.lineno}: {module}")

    assert not forbidden_imports, (
        f"Forbidden ORM/database imports in {rel_path}: {forbidden_imports}"
    )


@pytest.mark.parametrize(
    "rel_path",
    NO_BROAD_EXCEPT_MODULES,
    ids=lambda p: Path(p).name,
)
def test_layer_modules_have_no_broad_exception_handlers(rel_path: str) -> None:
    """Consolidated endpoints/services must not use bare except or except Exception."""
    module_path = REPO_ROOT / rel_path
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    broad_handlers = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler) and _is_broad_exception_handler(node)
    ]
    assert not broad_handlers, (
        f"Broad exception handler(s) found in {rel_path} at lines {broad_handlers}"
    )


@pytest.mark.parametrize(
    "rel_path",
    NO_SUPPRESSION_MODULES,
    ids=lambda p: Path(p).name,
)
def test_layer_modules_have_no_lint_or_type_suppressions(rel_path: str) -> None:
    """Consolidated endpoints/services must not contain inline noqa or type: ignore."""
    module_path = REPO_ROOT / rel_path
    source = module_path.read_text(encoding="utf-8")
    assert "type: ignore" not in source, f"Found 'type: ignore' in {rel_path}"
    assert "noqa" not in source, f"Found 'noqa' in {rel_path}"
