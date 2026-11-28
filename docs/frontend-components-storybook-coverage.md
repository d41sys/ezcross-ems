# Frontend Components Storybook Coverage Audit

## Result

The repository tracks **220 files** under `frontend/components/**`:

- **98** files in `frontend/components/ui/**`
- **122** feature/application components outside `ui/**`
- **9** Storybook story files total
- All 9 existing stories are under `frontend/components/ui/**`
- No non-UI component directory currently has a Storybook story

Storybook was previously configured to scan only `components/ui/**`. Its discovery glob now scans all `components/**`, so future stories in feature directories will appear automatically. Existing coverage remains limited because most components require application data, providers, routing, charts, or domain-specific props.

## Current Storybook coverage

| Area | Tracked files | Story files | Coverage status |
|---|---:|---:|---|
| `components/ui/**` | 98 | 9 | Partial primitive coverage |
| `components/motion/**` | 5 | 0 | Missing |
| `components/layout/**` | 14 | 0 | Missing |
| `components/energy-system/**` | 27 | 0 | Missing |
| `components/experiments/**` | 18 | 0 | Missing |
| `components/dashboard/**` | 11 | 0 | Missing |
| `components/charts/**` | 6 | 0 | Missing |
| `components/library/**` | 3 | 0 | Missing |
| `components/datasets/**` | 5 | 0 | Missing |
| `components/workspace/**` | 2 | 0 | Missing |
| `components/providers/**` | 4 | 0 | Infrastructure; compose in harness |
| Remaining feature folders | 27 | 0 | Missing or integration-only |

The non-UI count includes feature components such as dashboard shells, energy-system nodes, experiment workflows, visualization clients, library tabs, and modal/dialog compositions. These should not be rendered by blindly importing every file: several require real API-shaped fixtures or provider wrappers.

## What can be reviewed directly

### Tier 1 — isolated components

Create stories first for components that accept ordinary props and can render with static fixtures:

- `components/layout/**`: breadcrumb, page header, page section, sidebar primitives
- `components/motion/**`: fade-in, stagger list, animated number, page transition
- `components/energy-system/nodes/**`: node shells and asset node states
- `components/experiments/**`: experiment card, run log, KPI card, accuracy charts with fixture data
- `components/dashboard/**`: presentational cards and dashboard loading states
- `components/charts/**` (charts + visualization, one `Features/Charts & Visualization` page): chart states with static datasets

### Tier 2 — provider-backed components

Add a shared Storybook decorator/harness for:

- NextAuth/session context
- Zustand stores
- TanStack Query with a static query client
- Next.js router/navigation
- theme provider
- React Flow for energy-system diagrams

Then cover workspace shells, environment editors, library tabs, and visualization clients using deterministic fixtures.

### Tier 3 — integration-only surfaces

Keep these as Playwright/E2E coverage instead of forcing them into isolated stories:

- authenticated dashboard flows
- upload and API mutation workflows
- full environment editor flows
- route-level pages and server-component composition

## Recommended review order

1. Expand isolated UI stories from 9 to the rest of the 98-file UI library.
2. Add `components/layout/**`, `components/motion/**`, and presentational dashboard stories.
3. Add deterministic domain fixtures for charts, energy nodes, experiments, and tables.
4. Add provider decorators for query, session, theme, router, and React Flow contexts.
5. Keep mutation-heavy and route-level components in Playwright rather than fake Storybook states.
6. Add `@storybook/addon-a11y` checks and light/dark visual review to every story group.

## Verification target

A component is considered Storybook-covered only when its story exposes the meaningful states, not merely when the file appears in the sidebar:

- default and empty state
- loading/error/disabled state where applicable
- light and dark themes
- narrow and wide layout
- keyboard/focus behavior
- realistic fixture data
- accessibility panel with no new violations

The Storybook discovery change is in `frontend/.storybook/main.ts`. The existing 9 UI stories remain unchanged; no unsafe auto-generated stories were added for components that require runtime context.
