"""Search over the papers uploaded to workspace libraries: a wrapper around ``ragkit``.

ragkit only retrieves; the caller (the agent) writes and cites the answer. The
``uploads/<workspace>/references`` directory of a workspace is one ragkit corpus.
ragkit indexes it on the first search and keeps the text and embeddings of each
paper in ``uploads/<workspace>/references_index``, so a restart or an upload only
indexes the new files. ragkit is an optional dependency, imported lazily.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Final

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reference import Reference
from app.models.user import User
from app.repositories import reference_repository, workspace_repository
from app.schemas.library import (
    ReferenceMatch,
    ReferenceSearchHit,
    ReferenceSearchRequest,
    ReferenceSearchResponse,
)
from app.services import library_service

SEARCHABLE_SUFFIXES: Final[frozenset[str]] = frozenset({".pdf", ".md", ".txt"})
DEFAULT_BUDGET_TOKENS: Final[int] = 36_000  # ragkit's default for paged PDFs
# ragkit's measured setting for questions over several long papers (ragkit README, P-5)
COMPARE_WINDOW_TOKENS: Final[int] = 18_000
MIN_BUDGET_TOKENS: Final[int] = 1_000
MAX_BUDGET_TOKENS: Final[int] = 64_000
MAX_QUERY_LENGTH: Final[int] = 2_000
MAX_METADATA_LIMIT: Final[int] = 200


def _validate_positive_id(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_query(query: Any) -> str:
    if not isinstance(query, str):
        raise ValueError("query must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
        raise ValueError("query must not contain control characters")
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("query must not be empty")
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise ValueError(f"query length must not exceed {MAX_QUERY_LENGTH} characters")
    return cleaned


def escape_ilike(term: str) -> str:
    """Escape SQL ILIKE metacharacters (``\\``, ``%``, ``_``) for ``escape='\\\\'``."""
    cleaned = _validate_query(term)
    return cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_file_stem(file_path: Any) -> str:
    if not isinstance(file_path, str):
        raise ValueError("reference file_path must be a string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in file_path):
        raise ValueError("reference file_path must not contain control characters")
    if "\\" in file_path or (len(file_path) >= 2 and file_path[1] == ":"):
        raise ValueError("reference file_path is invalid")
    path = PurePosixPath(file_path)
    if path.is_absolute() or ".." in path.parts or not path.stem:
        raise ValueError("reference file_path is invalid")
    return path.stem


def _corpus_dir(workspace_id: int) -> Path | None:
    """The workspace's reference directory if it holds a file ragkit can read."""
    wid = _validate_positive_id(workspace_id, "workspace_id")
    base = library_service.UPLOAD_DIR
    resolved_base = base.resolve()
    path = base / str(wid) / "references"
    if not path.is_dir():
        return None
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_base):
        raise ValueError("Corpus directory escapes upload root")
    searchable = False
    for entry in path.iterdir():
        resolved_entry = entry.resolve()
        if not resolved_entry.is_relative_to(resolved_path):
            raise ValueError("Corpus entry escapes corpus directory")
        if entry.is_file() and entry.suffix.lower() in SEARCHABLE_SUFFIXES:
            searchable = True
    return path if searchable else None


def _unavailable(reason: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Paper search is not available: {reason}",
    )


async def _resolve_authorized_workspace_ids(
    db: AsyncSession, user: User, workspace_id: int | None
) -> list[int]:
    if db is None:
        raise ValueError("db session must not be None")
    if user is None:
        raise ValueError("user must not be None")
    user_id = _validate_positive_id(getattr(user, "id", None), "user.id")

    if workspace_id is None:
        workspaces = await workspace_repository.list_for_user(db, user_id)
        return sorted(
            {
                _validate_positive_id(getattr(w, "id", None), "workspace.id")
                for w in workspaces
            }
        )

    try:
        wid = _validate_positive_id(workspace_id, "workspace_id")
    except ValueError as exc:  # no workspace has a non-positive id
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        ) from exc
    member = await workspace_repository.get_member(db, wid, user_id)
    if (
        not member
        or getattr(member, "workspace_id", wid) != wid
        or getattr(member, "user_id", user_id) != user_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )
    return [wid]


async def search_reference_metadata(
    db: AsyncSession,
    user: User,
    query: str,
    *,
    workspace_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Reference]:
    """Tenant-scoped SQL ILIKE metadata search over titles, authors, and descriptions."""
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not (1 <= limit <= MAX_METADATA_LIMIT)
    ):
        raise ValueError(f"limit must be an integer between 1 and {MAX_METADATA_LIMIT}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")

    escaped = escape_ilike(query)
    workspace_ids = await _resolve_authorized_workspace_ids(db, user, workspace_id)
    if not workspace_ids:
        return []

    pattern = f"%{escaped}%"
    stmt = (
        select(Reference)
        .where(Reference.workspace_id.in_(workspace_ids))
        .where(
            or_(
                Reference.title.ilike(pattern, escape="\\"),
                Reference.authors.ilike(pattern, escape="\\"),
                Reference.description.ilike(pattern, escape="\\"),
            )
        )
        .order_by(Reference.created_at.desc(), Reference.id.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def search_references(
    db: AsyncSession, user: User, data: ReferenceSearchRequest
) -> ReferenceSearchResponse:
    """The uploaded papers of the user's workspaces that best match the query."""
    if db is None:
        raise ValueError("db session must not be None")
    if user is None:
        raise ValueError("user must not be None")
    if data is None:
        raise ValueError("data must not be None")

    query = getattr(data, "query", None)
    if not isinstance(query, str):
        raise ValueError("query must be a string")
    # newlines and tabs are ordinary in a question; other control characters are not
    if any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in query):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="query must not contain control characters",
        )
    # a blank query reaches ragkit, which rejects it (422) when there is a corpus
    query = query.strip() or query
    compare = getattr(data, "compare", False)
    if not isinstance(compare, bool):
        raise ValueError("compare must be a boolean")

    max_tokens = getattr(data, "max_tokens", None)
    if max_tokens is None:
        total_budget = DEFAULT_BUDGET_TOKENS
    else:
        if (
            isinstance(max_tokens, bool)
            or not isinstance(max_tokens, int)
            or not (MIN_BUDGET_TOKENS <= max_tokens <= MAX_BUDGET_TOKENS)
        ):
            raise ValueError(
                f"max_tokens must be an integer between {MIN_BUDGET_TOKENS} "
                f"and {MAX_BUDGET_TOKENS}"
            )
        total_budget = max_tokens

    workspace_ids = await _resolve_authorized_workspace_ids(
        db, user, getattr(data, "workspace_id", None)
    )

    documents: list[str] | None = None  # ragkit file ids to search inside
    raw_ref_id = getattr(data, "reference_id", None)
    if raw_ref_id is not None:
        try:
            ref_id = _validate_positive_id(raw_ref_id, "reference_id")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found"
            ) from exc
        reference = await reference_repository.get_by_id(db, ref_id)
        stem: str | None = None
        if (
            reference is not None
            and reference.workspace_id in workspace_ids
            and reference.file_path
        ):
            try:
                stem = _validate_file_stem(reference.file_path)
            except ValueError:  # an unusable stored path: the paper can't be searched
                pass
        if reference is None or stem is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found"
            )
        workspace_ids = [reference.workspace_id]
        documents = [stem]

    corpora: list[tuple[int, Path]] = []
    for workspace_id in workspace_ids:
        corpus_dir = _corpus_dir(workspace_id)
        if corpus_dir is not None:
            corpora.append((workspace_id, corpus_dir))

    response = ReferenceSearchResponse(
        query=query, retriever=None, estimated_tokens=0, papers=[]
    )
    if not corpora:
        return response
    try:
        import ragkit  # type: ignore[import-untyped]
    except ImportError as exc:
        raise _unavailable("ragkit is not installed") from exc

    # shortcut: the budget is split evenly over the workspaces that hold papers; build
    # one merged index when users search several paper libraries at once.
    budget = max(1, total_budget // len(corpora))
    resolved_base = library_service.UPLOAD_DIR.resolve()

    for workspace_id, corpus_dir in corpora:
        index_dir = corpus_dir.with_name("references_index")
        if not index_dir.resolve().is_relative_to(resolved_base):
            raise ValueError("Index directory escapes upload root")

        references = await reference_repository.list_for_workspace(db, workspace_id)
        by_file: dict[str, Reference] = {}
        for ref in references:
            if ref.workspace_id != workspace_id or not ref.file_path:
                continue
            try:
                file_stem = _validate_file_stem(ref.file_path)
            except ValueError:  # an unusable stored path hides that paper only
                continue
            by_file[file_stem] = ref

        try:
            # ragkit is synchronous and CPU-bound; keep it off the event loop.
            result = await run_in_threadpool(
                ragkit.search,
                query,
                corpus_dir=corpus_dir,
                budget_tokens=budget,
                window_tokens=COMPARE_WINDOW_TOKENS if compare else None,
                # a sibling folder: a cache file inside the corpus would be searched
                index_dir=index_dir,
                documents=documents,
            )
        except ImportError as exc:  # PDFs need ragkit's [pdf] extra
            raise _unavailable("a PDF reader is not installed") from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc

        payload: Any = result.to_dict()
        if not isinstance(payload, Mapping):
            raise ValueError("Retriever returned a malformed search payload")

        estimated_tokens = payload.get("estimated_tokens", 0)
        if (
            isinstance(estimated_tokens, bool)
            or not isinstance(estimated_tokens, int)
            or estimated_tokens < 0
        ):
            raise ValueError("Retriever returned an invalid estimated_tokens count")

        response.retriever = payload.get("retriever")
        response.estimated_tokens += estimated_tokens

        for article in payload.get("articles") or []:
            if (
                not isinstance(article, Mapping)
                or "id" not in article
                or "text" not in article
            ):
                raise ValueError("Retriever returned a malformed article entry")
            reference = by_file.get(str(article["id"]))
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

        for match in payload.get("also_matched") or []:
            if not isinstance(match, Mapping) or "id" not in match:
                raise ValueError("Retriever returned a malformed also_matched entry")
            reference = by_file.get(str(match["id"]))
            if reference is None:
                continue
            response.also_matched.append(
                ReferenceMatch(
                    reference_id=reference.id,
                    workspace_id=workspace_id,
                    title=reference.title,
                    authors=reference.authors,
                    year=reference.year,
                    pages=match.get("pages"),
                )
            )
    return response
