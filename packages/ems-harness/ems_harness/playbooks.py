"""Playbooks: procedural memory the agent writes from experience, loaded on demand.

Agents read *active* playbooks (list = names + triggers; read = full text).
``propose_playbook`` only writes a *candidate*. A candidate becomes active only
through :func:`ems_harness.evaluation.admit_candidates`, which replays a
validation split that is strictly later in time than the incident it was
learned from and never touches the test split.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_SLUG = re.compile(r"[^a-z0-9]+")
_SAFE_NAME = re.compile(r"\A[a-z0-9][a-z0-9\-]{0,47}\Z")


def _validate_playbook_name(name: str) -> str:
    if not name or "\x00" in name or not _SAFE_NAME.match(name):
        raise ValueError(f"unsafe playbook name: {name!r}")
    return name


def _safe_playbook_path(directory: Path, name: str) -> Path:
    safe_name = _validate_playbook_name(name)
    root = directory.resolve()
    target = (root / f"{safe_name}.md").resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"playbook path escapes directory: {name!r}")
    return target


def _single_line(text: str) -> str:
    return " ".join(text.replace("\r", " ").replace("\n", " ").split())


@dataclass(frozen=True)
class Playbook:
    name: str
    when: str
    procedure: str
    learned_from: str
    learned_at: datetime

    def render(self) -> str:
        name = _validate_playbook_name(self.name)
        when = _single_line(self.when)
        learned_from = _single_line(self.learned_from)
        return (
            f"---\nname: {name}\nwhen: {when}\nlearned_from: {learned_from}\n"
            f"learned_at: {self.learned_at.isoformat()}\n---\n{self.procedure.strip()}\n"
        )

    @classmethod
    def parse(cls, text: str) -> Playbook:
        match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
        if not match:
            raise ValueError("playbook needs a --- front matter block")
        meta = dict(line.split(": ", 1) for line in match.group(1).splitlines() if ": " in line)
        for required in ("name", "when", "learned_at"):
            if required not in meta:
                raise ValueError(f"playbook front matter missing {required!r}")
        name = _validate_playbook_name(meta["name"])
        return cls(
            name=name,
            when=meta["when"],
            procedure=match.group(2).strip(),
            learned_from=meta.get("learned_from", ""),
            learned_at=datetime.fromisoformat(meta["learned_at"]),
        )


@dataclass(frozen=True)
class PlaybookLibrary:
    root: Path

    @property
    def active_dir(self) -> Path:
        return self.root / "active"

    @property
    def candidate_dir(self) -> Path:
        return self.root / "candidates"

    def _load(self, directory: Path) -> list[Playbook]:
        if not directory.is_dir():
            return []
        return [Playbook.parse(p.read_text()) for p in sorted(directory.glob("*.md"))]

    def active(self, before: datetime | None = None) -> list[Playbook]:
        """Active playbooks, optionally only those learned strictly before ``before``."""
        books = self._load(self.active_dir)
        return [b for b in books if before is None or b.learned_at < before]

    def candidates(self) -> list[Playbook]:
        return self._load(self.candidate_dir)

    def propose(self, title: str, when: str, procedure: str, learned_from: str, learned_at: datetime) -> Playbook:
        name = _SLUG.sub("-", title.lower()).strip("-")[:48] or "playbook"
        book = Playbook(name, _single_line(when), procedure, _single_line(learned_from), learned_at)
        self.candidate_dir.mkdir(parents=True, exist_ok=True)
        _safe_playbook_path(self.candidate_dir, name).write_text(book.render())
        return book

    def promote(self, name: str) -> None:
        src = _safe_playbook_path(self.candidate_dir, name)
        self.active_dir.mkdir(parents=True, exist_ok=True)
        dst = _safe_playbook_path(self.active_dir, name)
        src.replace(dst)

    def reject(self, name: str) -> None:
        _safe_playbook_path(self.candidate_dir, name).unlink(missing_ok=True)
