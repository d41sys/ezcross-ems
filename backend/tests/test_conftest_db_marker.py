"""Unit tests for root conftest DB marker partitioning, clean_db, and test bcrypt speed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import tests.conftest as conftest_mod
from app.core.database import Base
from app.core.security import hash_password, verify_password


def test_pure_test_uses_fast_bcrypt_rounds() -> None:
    """Default tests use bcrypt cost 4 for fast auth fixtures without weakening prod code."""
    hashed = hash_password("demo1234")
    assert hashed.startswith("$2b$04$")
    assert verify_password("demo1234", hashed) is True
    assert verify_password("wrong-password", hashed) is False


@pytest.mark.real_bcrypt
def test_real_bcrypt_marker_uses_production_rounds() -> None:
    """Tests marked ``real_bcrypt`` opt back into the production bcrypt work factor (12)."""
    hashed = hash_password("demo1234")
    assert hashed.startswith("$2b$12$")
    assert verify_password("demo1234", hashed) is True


def test_build_clean_sql_includes_all_mapped_tables() -> None:
    """Dynamic TRUNCATE statement covers every ORM table including reserved names."""
    sql = str(conftest_mod._build_clean_sql())
    assert sql.startswith("TRUNCATE TABLE ")
    assert sql.endswith(" CASCADE")
    for expected in (
        '"users"',
        '"experiments"',
        '"references"',
        '"lecs"',
        '"buildings"',
    ):
        assert expected in sql
    for table in Base.metadata.sorted_tables:
        assert f'"{table.name}"' in sql


def test_pure_test_skips_db_marker_and_clean_db(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pure tests are not marked ``db`` and ``clean_db`` performs zero Postgres I/O."""
    assert request.node.get_closest_marker("db") is None

    class _ExplodingEngine:
        def begin(self) -> Any:
            raise AssertionError("Pure test must never touch PostgreSQL")

    monkeypatch.setattr(conftest_mod, "_db_was_used", False)
    monkeypatch.setattr(conftest_mod, "test_engine", _ExplodingEngine())

    # Invoke the underlying synchronous fixture function directly for deterministic check
    clean_db_fn = conftest_mod.clean_db._fixture_function
    assert clean_db_fn(request) is None
    assert conftest_mod._db_was_used is False


def test_collection_modifyitems_marks_db_fixtures_only() -> None:
    """Only items requesting a DB fixture receive the auto-applied ``db`` marker."""

    class _StubItem:
        def __init__(self, fixturenames: tuple[str, ...]) -> None:
            self.fixturenames = fixturenames
            self.markers: list[Any] = []

        def get_closest_marker(self, name: str) -> Any:
            return next((m for m in self.markers if m.name == name), None)

        def add_marker(self, marker: Any) -> None:
            self.markers.append(marker)

    pure_item = _StubItem(("tmp_path", "monkeypatch"))
    db_items = [_StubItem((name,)) for name in sorted(conftest_mod._DB_FIXTURE_NAMES)]

    conftest_mod.pytest_collection_modifyitems([pure_item, *db_items])  # type: ignore[list-item]

    assert pure_item.get_closest_marker("db") is None
    for item in db_items:
        assert item.get_closest_marker("db") is not None


def test_sessionfinish_noop_when_db_was_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``pytest_sessionfinish`` skips truncation and seeding when no DB test ran."""
    monkeypatch.setattr(conftest_mod, "_db_was_used", False)

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "asyncio.run must not be called when _db_was_used is False"
        )

    monkeypatch.setattr(conftest_mod.asyncio, "run", _boom)
    conftest_mod.pytest_sessionfinish(SimpleNamespace(), 0)  # type: ignore[arg-type]
