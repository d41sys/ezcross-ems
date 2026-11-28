# Issue tracker: GitHub Issues

Issues live in GitHub (`d41sys/ezcross-ems`); the timeline is the [Ezcross EMS Roadmap](https://github.com/users/d41sys/projects/4) project (Start/Target date, Priority, Milestone). Use the `gh` CLI. Linear (`D41-*`) is archived; migrated issues carry a `from: linear` label and the original Linear link in their body.

## Conventions

- **Labels**: `type: *` (chore, ci, docs, refactor, research), `bug`, `enhancement`, `priority: *` (urgent/high/medium/low), `area: *` (frontend, backend, optimization, design-system, infra), `epic`.
- **Milestones**: M1–M4, one per delivery phase, each with a due date.
- **Create**: `gh issue create --title "..." --label "type: chore,area: backend,priority: medium" --milestone "M1 · Repo hygiene & CI/CD" --body "..."`, then add it to the project: `gh project item-add 4 --owner d41sys --url <issue-url>`.
- **Read**: `gh issue view <N> --comments`
- **List**: `gh issue list --label "area: backend" --milestone "M1 · Repo hygiene & CI/CD"`
- **Comment**: `gh issue comment <N> --body "..."`
- **Close**: merge a PR whose body has `Closes #N`, or `gh issue close <N> --comment "..."`.
- **Sub-issues**: epics use GitHub sub-issues (GraphQL `addSubIssue`); progress shows on the parent.

## Pull requests as a triage surface

**PRs as a request surface: no.** *(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)*

## When a skill says "publish to the issue tracker"

Create a GitHub issue with the labels above and add it to the Roadmap project.

## When a skill says "fetch the relevant ticket"

`gh issue view <N> --comments`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a parent issue with sub-issues as tickets.

- **Map**: an issue titled `[Wayfinder Map] ...` labeled `wayfinder:map`; holds Notes, Decisions-so-far, and Fog.
- **Child ticket**: a sub-issue of the map labeled `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`).
- **Blocking**: `Blocked by: #N` line in the body.
- **Frontier query**: open sub-issues of the map without open blockers or an assignee; first in order wins.
- **Claim**: `gh issue edit <N> --add-assignee @me`.
- **Resolve**: comment the resolution, close the issue, append key decisions to the map issue body.
