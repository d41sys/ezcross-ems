"""Machine-verifiable consistency tests for ADRs and system architecture decisions."""

from __future__ import annotations

import re
from pathlib import Path

ADR_FILENAME_RE = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")
ADR_HEADING_RE = re.compile(r"^#\s+(\d{4})\.\s+(.+)$")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
STATUS_OR_DECISION_RE = re.compile(
    r"(^##\s+(Status|Decision)\b|^##\s+Why keep these implementations\?$"
    r"|\*\*Status:\*\*|\*\*Status:|Superseded by|Decided by|accepted the system architecture)",
    re.IGNORECASE | re.MULTILINE,
)

EXPECTED_SECTION_5_3_BOXES: tuple[str, ...] = (
    "UI",
    "Desktop shell and local supervisor",
    "API, jobs, scheduler, engines",
    "Site model",
    "Agent",
)

EXPECTED_ADR_0018_BLOCK_PREFIXES: tuple[str, ...] = (
    "UI",
    "Desktop shell",
    "API",
    "Site model",
    "AI agent",
)

EXPECTED_SPIKE_TARGETS: tuple[str, ...] = (
    "../research/platform/spikes/204-shell-test-macos.md",
    "../research/platform/spikes/205-site-model-wasm.md",
    "../research/platform/spikes/206-agent-tool-link.md",
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _adr_dir() -> Path:
    return _repo_root() / "docs" / "adr"


def _system_architecture_path() -> Path:
    return _repo_root() / "docs" / "architecture" / "system-architecture.md"


def _iter_adr_files() -> list[tuple[int, Path]]:
    adrs: list[tuple[int, Path]] = []
    for path in sorted(_adr_dir().glob("*.md")):
        match = ADR_FILENAME_RE.match(path.name)
        assert match is not None, f"Unexpected ADR filename format: {path.name}"
        adrs.append((int(match.group(1)), path))
    return adrs


def _strip_fenced_code_blocks(markdown: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def _extract_relative_links(md_path: Path) -> list[str]:
    text = _strip_fenced_code_blocks(md_path.read_text(encoding="utf-8"))
    relative_links: list[str] = []
    for match in MARKDOWN_LINK_RE.finditer(text):
        raw_target = match.group(1).strip().strip("<>")
        target_without_title = raw_target.split()[0] if raw_target else ""
        target = target_without_title.split("#", 1)[0]
        if not target or target.startswith(("http://", "https://", "mailto:")):
            continue
        relative_links.append(target)
    return relative_links


def _assert_relative_links_exist(md_path: Path) -> list[str]:
    repo_root = _repo_root()
    links = _extract_relative_links(md_path)
    missing: list[str] = []
    for target in links:
        resolved = (md_path.parent / target).resolve()
        if not resolved.exists():
            missing.append(f"{md_path.relative_to(repo_root)} -> {target}")
    assert not missing, f"Broken relative Markdown links: {missing}"
    return links


def _extract_section(markdown: str, heading_prefix: str) -> str:
    lines = markdown.splitlines()
    start_idx: int | None = None
    heading_level = len(heading_prefix.split()[0])
    for idx, line in enumerate(lines):
        if line.strip() == heading_prefix:
            start_idx = idx + 1
            break
    assert start_idx is not None, f"Heading not found: {heading_prefix!r}"

    collected: list[str] = []
    for line in lines[start_idx:]:
        stripped = line.lstrip()
        if stripped.startswith("#"):
            hashes = len(stripped) - len(stripped.lstrip("#"))
            if hashes <= heading_level and stripped[hashes : hashes + 1] == " ":
                break
        collected.append(line)
    return "\n".join(collected)


def _parse_first_markdown_table(section_text: str) -> list[dict[str, str]]:
    table_lines: list[str] = []
    in_table = False
    for raw_line in section_text.splitlines():
        line = raw_line.strip()
        if line.startswith("|") and line.endswith("|"):
            table_lines.append(line)
            in_table = True
        elif in_table:
            break

    assert len(table_lines) >= 3, "Expected a Markdown table with header and data rows"
    headers = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for data_line in table_lines[2:]:
        cells = [cell.strip() for cell in data_line.strip("|").split("|")]
        assert len(cells) == len(headers), (
            f"Table row column mismatch: expected {len(headers)}, got {len(cells)} in {data_line!r}"
        )
        rows.append(dict(zip(headers, cells, strict=True)))
    return rows


def test_adr_files_are_sequential_and_cover_0001_to_0018() -> None:
    adrs = _iter_adr_files()
    numbers = [num for num, _ in adrs]
    assert numbers, "No ADR files found in docs/adr/"
    assert numbers[0] == 1, f"ADRs must start at 0001, got {numbers[0]:04d}"
    assert numbers[-1] >= 18, (
        f"Expected ADRs through at least 0018, got {numbers[-1]:04d}"
    )
    assert numbers == list(range(1, numbers[-1] + 1)), (
        f"ADR numbering must be contiguous without duplicates or gaps: {numbers}"
    )


def test_all_adrs_have_titles_status_metadata_and_valid_links() -> None:
    for number, path in _iter_adr_files():
        text = path.read_text(encoding="utf-8")
        non_empty_lines = [line.strip() for line in text.splitlines() if line.strip()]
        assert non_empty_lines, f"ADR file is empty: {path.name}"

        heading_match = ADR_HEADING_RE.match(non_empty_lines[0])
        assert heading_match is not None, (
            f"First line of {path.name} must match '# NNNN. Title': {non_empty_lines[0]!r}"
        )
        assert int(heading_match.group(1)) == number, (
            f"Heading number does not match filename in {path.name}"
        )
        assert heading_match.group(2).strip(), f"Title must be non-empty in {path.name}"

        assert STATUS_OR_DECISION_RE.search(text) is not None, (
            f"Missing status or decision metadata in {path.name}"
        )

        if "## Status" in text:
            status_body = _extract_section(text, "## Status").strip()
            assert status_body, f"Empty '## Status' section in {path.name}"

        _assert_relative_links_exist(path)


def test_adr_0018_covers_all_five_blocks_and_links_real_evidence() -> None:
    adr_0018 = _adr_dir() / "0018-technology-stack-per-block.md"
    assert adr_0018.exists(), "docs/adr/0018-technology-stack-per-block.md must exist"

    text = adr_0018.read_text(encoding="utf-8")
    status_section = _extract_section(text, "## Status")
    assert "Accepted" in status_section
    assert ISO_DATE_RE.search(status_section) is not None, (
        "ADR 0018 Status section must include an ISO date (YYYY-MM-DD)"
    )

    for required_heading in (
        "## Context",
        "## Decision",
        "## Evidence and Measured Numbers",
        "## Rejected Alternatives and Tradeoffs",
        "## Open Evidence Gaps and Revisit Triggers",
        "## Consequences",
    ):
        section_body = _extract_section(text, required_heading).strip()
        assert section_body, f"ADR 0018 section {required_heading!r} must be non-empty"

    decision_rows = _parse_first_markdown_table(_extract_section(text, "## Decision"))
    assert len(decision_rows) == 5, (
        f"Expected 5 architecture blocks in ADR 0018 Decision table, got {len(decision_rows)}"
    )
    block_names = [
        row["Architecture block (§5.3)"].replace("**", "") for row in decision_rows
    ]
    for expected_prefix in EXPECTED_ADR_0018_BLOCK_PREFIXES:
        assert any(name.startswith(expected_prefix) for name in block_names), (
            f"ADR 0018 Decision table missing block starting with {expected_prefix!r}; got {block_names}"
        )
    for row in decision_rows:
        assert row["Decided technology"], f"Empty decision cell in row: {row}"

    links = _assert_relative_links_exist(adr_0018)
    for spike_target in EXPECTED_SPIKE_TARGETS:
        assert spike_target in links, (
            f"ADR 0018 must link measured spike {spike_target}"
        )
    assert "../architecture/system-architecture.md" in links
    for prior_adr in (
        "0007-ezc-server-agent-host.md",
        "0011-grow-the-platform-out-of-the-current-app.md",
        "0012-desktop-window-electron.md",
        "0014-system-architecture-agreed.md",
        "0015-desktop-design-system-on-existing-primitives.md",
        "0016-ioe-algorithm-direction.md",
        "0017-keep-dispatch-by-objective.md",
    ):
        assert prior_adr in links, f"ADR 0018 must link prior ADR {prior_adr}"


def test_system_architecture_section_5_3_marks_every_block_decided() -> None:
    arch_path = _system_architecture_path()
    assert arch_path.exists()
    text = arch_path.read_text(encoding="utf-8")

    section_5_3 = _extract_section(text, "### 5.3 Technology per box")
    rows = _parse_first_markdown_table(section_5_3)

    actual_boxes = tuple(row["Box"] for row in rows)
    assert actual_boxes == EXPECTED_SECTION_5_3_BOXES, (
        f"Unexpected §5.3 boxes: {actual_boxes!r} != {EXPECTED_SECTION_5_3_BOXES!r}"
    )

    for row in rows:
        combined = " ".join(row.values())
        assert "**Decided**" in row["Status"], (
            f"§5.3 row for {row['Box']!r} must be marked **Decided** in Status"
        )
        assert "../adr/0018-technology-stack-per-block.md" in combined, (
            f"§5.3 row for {row['Box']!r} must link to ADR 0018"
        )

    for spike_target in EXPECTED_SPIKE_TARGETS:
        assert spike_target in section_5_3, (
            f"§5.3 must preserve historical evidence link {spike_target}"
        )


def test_system_architecture_has_no_broken_relative_links() -> None:
    arch_path = _system_architecture_path()
    links = _assert_relative_links_exist(arch_path)
    assert "../adr/0018-technology-stack-per-block.md" in links
