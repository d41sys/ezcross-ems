import sys
import uuid
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient

from app.services import library_service

URL = "/api/v1/library/references/search"


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def fake_ragkit(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Stub ``ragkit``: every file of the corpus directory is returned as one article."""
    calls: list[dict[str, Any]] = []

    def search(query: str, **kwargs: Any) -> SimpleNamespace:
        calls.append({"query": query, **kwargs})
        files = sorted(Path(kwargs["corpus_dir"]).iterdir())
        articles = [
            {"id": f.stem, "text": f"text of {f.name}", "pages": "1-2", "rank": i}
            for i, f in enumerate(files, 1)
        ]
        payload = {
            "query": query,
            "retriever": "hybrid+ce",
            "articles": articles,
            "estimated_tokens": 10 * len(articles),
        }
        return SimpleNamespace(to_dict=lambda: payload)

    module = ModuleType("ragkit")
    module.search = search  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ragkit", module)
    return calls


async def _workspace_id(client: AsyncClient) -> int:
    workspace_id: int = (await client.get("/api/v1/workspaces")).json()[0]["id"]
    return workspace_id


async def _upload_paper(client: AsyncClient, workspace_id: int) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/library/references",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={
            "title": "A Time Series is Worth 64 Words",
            "ref_type": "PAPER",
            "authors": "Nie et al.",
            "year": "2023",
        },
        files={"file": ("patchtst.pdf", BytesIO(b"%PDF-1.4"), "application/pdf")},
    )
    assert response.status_code == 201, response.text
    paper: dict[str, Any] = response.json()
    return paper


async def test_search_returns_uploaded_papers_with_their_library_entry(
    auth_client: AsyncClient, upload_dir: Path, fake_ragkit: list[dict[str, Any]]
) -> None:
    workspace_id = await _workspace_id(auth_client)
    paper = await _upload_paper(auth_client, workspace_id)
    corpus_dir = upload_dir / str(workspace_id) / "references"
    (corpus_dir / "left_behind.pdf").write_bytes(b"%PDF-1.4")  # no library entry

    response = await auth_client.post(URL, json={"query": "patching"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["retriever"] == "hybrid+ce"
    assert body["papers"] == [
        {
            "reference_id": paper["id"],
            "workspace_id": workspace_id,
            "title": "A Time Series is Worth 64 Words",
            "authors": "Nie et al.",
            "year": 2023,
            "doi": None,
            "url": None,
            "pages": "1-2",
            "text": f"text of {Path(paper['file_path']).name}",
        }
    ]
    assert fake_ragkit[0]["corpus_dir"] == corpus_dir
    assert fake_ragkit[0]["budget_tokens"] == 36_000
    assert fake_ragkit[0]["index_dir"] == corpus_dir.parent / "references_index"


async def test_search_passes_the_token_budget_and_the_compare_window(
    auth_client: AsyncClient, upload_dir: Path, fake_ragkit: list[dict[str, Any]]
) -> None:
    workspace_id = await _workspace_id(auth_client)
    await _upload_paper(auth_client, workspace_id)
    body = {"query": "patching", "max_tokens": 8000, "workspace_id": workspace_id}
    response = await auth_client.post(URL, json=body)
    assert response.status_code == 200, response.text
    assert fake_ragkit[0]["budget_tokens"] == 8000
    assert fake_ragkit[0]["window_tokens"] is None
    response = await auth_client.post(URL, json={**body, "compare": True})
    assert response.status_code == 200, response.text
    assert fake_ragkit[1]["window_tokens"] == 18_000


async def test_search_of_an_empty_library_returns_no_papers_without_ragkit(
    auth_client: AsyncClient, upload_dir: Path, fake_ragkit: list[dict[str, Any]]
) -> None:
    response = await auth_client.post(URL, json={"query": "patching"})
    assert response.status_code == 200, response.text
    assert response.json()["papers"] == []
    assert response.json()["retriever"] is None
    assert fake_ragkit == []


async def test_search_never_reads_a_workspace_the_user_is_not_a_member_of(
    auth_client: AsyncClient, upload_dir: Path, fake_ragkit: list[dict[str, Any]]
) -> None:
    workspace_id = await _workspace_id(auth_client)
    await _upload_paper(auth_client, workspace_id)
    registered = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "email": f"outsider-{uuid.uuid4().hex[:8]}@example.com",
            "password": "testpassword123",
            "name": "Outsider",
        },
    )
    assert registered.status_code == 201, registered.text
    outsider = {"Authorization": f"Bearer {registered.json()['access_token']}"}

    named = await auth_client.post(
        URL, json={"query": "patching", "workspace_id": workspace_id}, headers=outsider
    )
    own = await auth_client.post(URL, json={"query": "patching"}, headers=outsider)

    assert named.status_code == 404
    assert own.status_code == 200
    assert own.json()["papers"] == []
    assert fake_ragkit == []


async def test_search_requires_auth(client: AsyncClient) -> None:
    response = await client.post(URL, json={"query": "x"})
    assert response.status_code in (401, 403)  # HTTPBearer: depends on FastAPI version


@pytest.mark.parametrize(
    "body",
    [{"query": ""}, {}, {"query": "x", "max_tokens": 10}],
)
async def test_search_rejects_invalid_request(
    auth_client: AsyncClient, body: dict[str, Any]
) -> None:
    response = await auth_client.post(URL, json=body)
    assert response.status_code == 422


async def test_search_503_when_ragkit_missing(
    auth_client: AsyncClient, upload_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _upload_paper(auth_client, await _workspace_id(auth_client))
    monkeypatch.setitem(sys.modules, "ragkit", None)  # import raises ImportError
    response = await auth_client.post(URL, json={"query": "x"})
    assert response.status_code == 503
    assert "Paper search is not available" in response.json()["detail"]
