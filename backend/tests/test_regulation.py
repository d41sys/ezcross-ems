import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient

URL = "/api/v1/regulation/search"
PAYLOAD = {
    "query": "How must congestion be managed?",
    "articles": [
        {
            "id": "reg_2019_943_art16",
            "act": "Regulation (EU) 2019/943 (electricity market regulation)",
            "celex": "32019R0943",
            "article": "16",
            "heading": "General principles of capacity allocation and congestion management",
            "text": "Network congestion problems shall be addressed with non-discriminatory market-based solutions ...",
            "rank": 1,
            "url": "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02019R0943-20240716",
            "version": "consolidated version of 2024-07-16",
        }
    ],
    "retriever": "hybrid+ce",
    "estimated_tokens": 42,
    "answerable_score": None,
}


@pytest.fixture
def fake_ragkit(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Stub ``ragkit`` in sys.modules; returns the recorded search calls."""
    calls: list[dict[str, Any]] = []

    def search(query: str, **kwargs: Any) -> SimpleNamespace:
        calls.append({"query": query, **kwargs})
        if query == "bad":
            raise ValueError("unknown retriever")
        score = {"offtopic": -4.0, "bm25": 3.0}.get(query, 1.5)
        threshold = None if query == "bm25" else -0.74
        payload = {
            **PAYLOAD,
            "query": query,
            "answerable_score": score,
            "answerable_threshold": threshold,
        }
        return SimpleNamespace(to_dict=lambda: payload)

    module = ModuleType("ragkit")
    module.search = search  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ragkit", module)
    return calls


async def test_search_returns_ragkit_result(
    auth_client: AsyncClient, fake_ragkit: list[dict[str, Any]]
) -> None:
    response = await auth_client.post(
        URL, json={"query": "data access", "max_tokens": 4000}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "data access"
    assert body["retriever"] == "hybrid+ce"
    assert body["articles"][0]["id"] == "reg_2019_943_art16"
    assert body["articles"][0]["version"] == "consolidated version of 2024-07-16"
    assert body["answerable_score"] == 1.5
    assert body["answerable"] is True
    assert fake_ragkit == [
        {"query": "data access", "budget_tokens": 4000, "answerable": True}
    ]


async def test_search_uses_ragkit_default_budget(
    auth_client: AsyncClient, fake_ragkit: list[dict[str, Any]]
) -> None:
    response = await auth_client.post(URL, json={"query": "data access"})
    assert response.status_code == 200
    assert fake_ragkit == [{"query": "data access", "answerable": True}]


@pytest.mark.parametrize(
    ("query", "answerable"),
    [("data access", True), ("offtopic", False), ("bm25", None)],
)
async def test_search_reports_the_coverage_check(
    auth_client: AsyncClient,
    fake_ragkit: list[dict[str, Any]],
    query: str,
    answerable: bool | None,
) -> None:
    response = await auth_client.post(URL, json={"query": query})
    assert response.status_code == 200
    body = response.json()
    assert body["answerable"] is answerable
    assert body["answerable_threshold"] == (None if query == "bm25" else -0.74)


async def test_search_requires_auth(
    client: AsyncClient, fake_ragkit: list[dict[str, Any]]
) -> None:
    response = await client.post(URL, json={"query": "x"})
    assert response.status_code in (401, 403)  # HTTPBearer: depends on FastAPI version
    assert fake_ragkit == []


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "x" * 2001},
        {},
        {"query": "x", "max_tokens": 10},
        {"query": "x", "max_tokens": 10**6},
    ],
)
async def test_search_rejects_invalid_request(
    auth_client: AsyncClient, fake_ragkit: list[dict[str, Any]], body: dict[str, Any]
) -> None:
    response = await auth_client.post(URL, json=body)
    assert response.status_code == 422
    assert fake_ragkit == []


async def test_search_maps_ragkit_value_error_to_422(
    auth_client: AsyncClient, fake_ragkit: list[dict[str, Any]]
) -> None:
    response = await auth_client.post(URL, json={"query": "bad"})
    assert response.status_code == 422
    assert response.json()["detail"] == "unknown retriever"


async def test_search_503_when_ragkit_missing(
    auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ragkit", None)  # import raises ImportError
    response = await auth_client.post(URL, json={"query": "x"})
    assert response.status_code == 503
    assert "ragkit is not installed" in response.json()["detail"]
