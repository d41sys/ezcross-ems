"""Search over the papers uploaded to workspace libraries: a wrapper around ``ragkit``.

ragkit only retrieves; the caller (the agent) writes and cites the answer. The
``uploads/<workspace>/references`` directory of a workspace is one ragkit corpus.
ragkit indexes it on the first search and keeps the text and embeddings of each
paper in ``uploads/<workspace>/references_index``, so a restart or an upload only
indexes the new files. ragkit is an optional dependency, imported lazily.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.repositories import reference_repository, workspace_repository
from app.schemas.library import (
    ReferenceMatch,
    ReferenceSearchHit,
    ReferenceSearchRequest,
    ReferenceSearchResponse,
)
from app.services import library_service

SEARCHABLE_SUFFIXES = {".pdf", ".md", ".txt"}  # what ragkit loads from a corpus
DEFAULT_BUDGET_TOKENS = 36_000  # ragkit's default for paged documents (PDFs)
# ragkit's measured setting for questions over several long papers (ragkit README, P-5)
COMPARE_WINDOW_TOKENS = 18_000


def _corpus_dir(workspace_id: int) -> Path | None:
    """The workspace's reference directory if it holds a file ragkit can read."""
    path = library_service.UPLOAD_DIR / str(workspace_id) / "references"
    if not path.is_dir():
        return None
    searchable = any(p.suffix.lower() in SEARCHABLE_SUFFIXES for p in path.iterdir())
    return path if searchable else None


def _unavailable(reason: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Paper search is not available: {reason}",
    )


async def search_references(
    db: AsyncSession, user: User, data: ReferenceSearchRequest
) -> ReferenceSearchResponse:
    """The uploaded papers of the user's workspaces that best match the query."""
    if data.workspace_id is None:
        workspaces = await workspace_repository.list_for_user(db, user.id)
        workspace_ids = sorted(w.id for w in workspaces)
    elif await workspace_repository.get_member(db, data.workspace_id, user.id):
        workspace_ids = [data.workspace_id]
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )
    documents: list[str] | None = None  # ragkit file ids to search inside
    if data.reference_id is not None:
        reference = await reference_repository.get_by_id(db, data.reference_id)
        if (
            reference is None
            or reference.workspace_id not in workspace_ids
            or not reference.file_path
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found"
            )
        workspace_ids = [reference.workspace_id]
        documents = [Path(reference.file_path).stem]
    corpora: list[tuple[int, Path]] = []
    for workspace_id in workspace_ids:
        corpus_dir = _corpus_dir(workspace_id)
        if corpus_dir is not None:
            corpora.append((workspace_id, corpus_dir))
    response = ReferenceSearchResponse(
        query=data.query, retriever=None, estimated_tokens=0, papers=[]
    )
    if not corpora:
        return response
    try:
        import ragkit  # type: ignore[import-untyped]
    except ImportError as exc:
        raise _unavailable("ragkit is not installed") from exc

    # shortcut: the budget is split evenly over the workspaces that hold papers; build
    # one merged index when users search several paper libraries at once.
    budget = (data.max_tokens or DEFAULT_BUDGET_TOKENS) // len(corpora)
    for workspace_id, corpus_dir in corpora:
        references = await reference_repository.list_for_workspace(db, workspace_id)
        by_file = {Path(r.file_path).stem: r for r in references if r.file_path}
        try:
            # ragkit is synchronous and CPU-bound; keep it off the event loop.
            result = await run_in_threadpool(
                ragkit.search,
                data.query,
                corpus_dir=corpus_dir,
                budget_tokens=budget,
                window_tokens=COMPARE_WINDOW_TOKENS if data.compare else None,
                # a sibling folder: a cache file inside the corpus would be searched
                index_dir=corpus_dir.with_name("references_index"),
                documents=documents,
            )
        except ImportError as exc:  # PDFs need ragkit's [pdf] extra
            raise _unavailable("a PDF reader is not installed") from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        payload: dict[str, Any] = result.to_dict()
        response.retriever = payload["retriever"]
        response.estimated_tokens += payload["estimated_tokens"]
        for article in payload["articles"]:
            reference = by_file.get(article["id"])
            if reference is None:  # a file without a library entry is never shown
                continue
            response.papers.append(
                ReferenceSearchHit(
                    reference_id=reference.id,
                    workspace_id=workspace_id,
                    title=reference.title,
                    authors=reference.authors,
                    year=reference.year,
                    doi=reference.doi,
                    url=reference.url,
                    pages=article.get("pages"),
                    text=article["text"],
                )
            )
        for match in payload["also_matched"]:
            reference = by_file.get(match["id"])
            if reference is None:
                continue
            response.also_matched.append(
                ReferenceMatch(
                    reference_id=reference.id,
                    workspace_id=workspace_id,
                    title=reference.title,
                    authors=reference.authors,
                    year=reference.year,
                    pages=match["pages"],
                )
            )
    return response
