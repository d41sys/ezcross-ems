#!/usr/bin/env python3
"""Regenerate docs/diagrams/digires-diagrams.html from the standalone diagram files.

Extracts each SVG and optional cards block, namespaces every SVG-local ID, and wraps
them in CSS-only radio tabs. Re-run after any standalone diagram edit:
    python3 docs/diagrams/build_combined.py
"""
import re
from pathlib import Path

D = Path(__file__).parent
FILES = [
    "digires-onboarding",
    "digires-high-level",
    "db-schema-experiments",
    "metalearn-sequence",
    "experiment-process",
]
LABELS = {
    "digires-onboarding": "Architecture",
    "digires-high-level": "High-Level",
    "db-schema-experiments": "DB Schema",
    "metalearn-sequence": "MetaLearn Sequence",
    "experiment-process": "Experiment Process",
}
HEADER = {
    "digires-onboarding": (
        "Architecture · Onboarding",
        "DigiRES Platform",
        "Energy-management platform: a Next.js frontend calls a FastAPI backend that orchestrates the optimizer, pure calculation modules, and async Celery jobs over PostgreSQL and Redis.",
    ),
    "digires-high-level": ("High-Level · Application Stack", "DigiRES High-Level Architecture",
        "Five functional phases over the container stack: sources feed the API tier, which computes through the engine and calculation layer, persists to storage, and surfaces through the dashboard. Celery orchestrates the async tier."),
    "db-schema-experiments": ("Database Schema · Experiment Subsystem", "Experiment Data Model",
        "The experiment subsystem of the DigiRES database: environments group buildings into LECs, users and workspaces own content, experiments carry engine config, runs and schedules drive execution. 35 tables total — this shows the core execution cluster. Every edge is a declared ForeignKey with its ON DELETE action."),
    "metalearn-sequence": ("Sequence · MetaLearn Package", "MetaLearn Aggregator Flow",
        "How a queued experiment reaches the MetaLearn package: the Celery task hands off to the experiment runner, which drives the bilevel day-ahead aggregator over rolling daily episodes."),
    "experiment-process": ("Process · Experiment Lifecycle", "From Wizard to Dashboard",
        "The path a planner's experiment takes: wizard submission, engine dispatch, Celery execution, results persistence, and dashboard visualization. Decision points branch on validation and engine readiness."),
}

def namespace_svg(svg: str, name: str) -> str:
    """Make one standalone SVG safe to embed beside the others."""
    ids = re.findall(r'\bid="([^"]+)"', svg)
    mapping = {identifier: f"{name}-{identifier}" for identifier in ids}
    svg = re.sub(r'\bid="([^"]+)"', lambda match: f'id="{mapping[match.group(1)]}"', svg)
    svg = re.sub(r'url\(#([^)]+)\)', lambda match: f'url(#{mapping.get(match.group(1), match.group(1))})', svg)

    def namespace_aria(match: re.Match[str]) -> str:
        ids = " ".join(mapping.get(identifier, identifier) for identifier in match.group(2).split())
        return f'{match.group(1)}"{ids}"'

    return re.sub(r'(aria-labelledby=)"([^"]+)"', namespace_aria, svg)


def extract(name: str) -> tuple[str, str, tuple[str, str, str], int]:
    text = (D / f"{name}.html").read_text()
    start = text.index("<svg")
    end = text.index("</svg>") + len("</svg>")
    svg = namespace_svg(text[start:end], name)
    view_box = re.search(r'\bviewBox="0 0 (\d+) \d+"', svg)
    if view_box is None:
        raise ValueError(f"{name}.html has no numeric SVG viewBox")
    cards = re.search(r'<div class="cards">.*(?=\n\s*<div class="footer")', text, re.S)
    return svg, (cards.group(0) if cards else ""), HEADER[name], int(view_box.group(1))

def build(template):
    inputs, tabs, panes, css_active, css_hide, css_focus = [], [], [], [], [], []
    for i, name in enumerate(FILES):
        svg, cards, (eyebrow, title, sub), min_width = extract(name)
        inputs.append(f'    <input type="radio" name="diagram-tab" id="tab-{i}" class="tab-radio"{" checked" if i == 0 else ""}>')
        tabs.append(f'      <label for="tab-{i}" class="tab">{LABELS[name]}</label>')
        pane = f'  <section class="pane" id="pane-{i}" data-source="{name}.html">\n'
        pane += f'    <div class="header">\n      <p class="header-eyebrow">{eyebrow}</p>\n      <h2>{title}</h2>\n      <p class="subtitle">{sub}</p>\n    </div>\n'
        pane += f'    <div class="diagram-container" style="--diagram-min-width:{min_width}px">\n{svg}\n    </div>\n'
        if cards:
            pane += cards + "\n"
        pane += "  </section>"
        panes.append(pane)
        css_active.append(f'    #tab-{i}:checked ~ .tabbar label[for="tab-{i}"] {{ color:var(--color-ink); background:#ffffff; border-color:var(--color-rule); box-shadow:0 1px 0 #ffffff; }}')
        css_hide.append(f'    #tab-{i}:not(:checked) ~ #pane-{i} {{ display:none; }}')
        # Focus ring keyed off the RADIO (sibling of .tabbar), styling its label.
        # A `label:has(input:focus-visible)` rule is dead here: inputs are siblings of
        # .tabbar, not children of the labels, so no label ever :has() a focused input.
        css_focus.append(f'    #tab-{i}:focus-visible ~ .tabbar label[for="tab-{i}"] {{ outline:2px solid var(--color-accent); outline-offset:2px; }}')
    out = template
    for token, value in [("@@INPUTS@@", "\n".join(inputs)), ("@@TABS@@", "\n".join(tabs)),
                         ("@@PANES@@", "\n".join(panes)), ("@@CSS_ACTIVE@@", "\n".join(css_active)),
                         ("@@CSS_HIDE@@", "\n".join(css_hide)), ("@@CSS_FOCUS@@", "\n".join(css_focus))]:
        out = out.replace(token, value)
    return out

if __name__ == "__main__":
    template = (D / "combined-template.html").read_text()
    html = build(template)
    (D / "digires-diagrams.html").write_text(html)
    print(f"regenerated digires-diagrams.html ({len(html)} bytes)")
