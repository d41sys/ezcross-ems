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


@dataclass(frozen=True)
class Playbook:
    name: str
    when: str
    procedure: str
    learned_from: str
    learned_at: datetime

    def render(self) -> str:
        return (
            f"---\nname: {self.name}\nwhen: {self.when}\nlearned_from: {self.learned_from}\n"
            f"learned_at: {self.learned_at.isoformat()}\n---\n{self.procedure.strip()}\n"
        )

    @classmethod
    def parse(cls, text: str) -> Playbook:
        match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
        if not match:
            raise ValueError("playbook needs a --- front matter block")
        meta = dict(line.split(": ", 1) for line in match.group(1).splitlines() if ": " in line)
        return cls(
            name=meta["name"],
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
        book = Playbook(name, when.strip(), procedure, learned_from, learned_at)
        self.candidate_dir.mkdir(parents=True, exist_ok=True)
        (self.candidate_dir / f"{name}.md").write_text(book.render())
        return book

    def promote(self, name: str) -> None:
        self.active_dir.mkdir(parents=True, exist_ok=True)
        (self.candidate_dir / f"{name}.md").replace(self.active_dir / f"{name}.md")

    def reject(self, name: str) -> None:
        (self.candidate_dir / f"{name}.md").unlink(missing_ok=True)
