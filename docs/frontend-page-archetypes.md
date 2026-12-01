# DigiRES Frontend Page Archetypes

## Purpose

These three archetypes are the reusable layout and composition contract for future DigiRES page work.

Each route family should map to exactly one archetype so layout grammar is chosen deliberately rather than ad hoc.

## Route Mapping

- `dashboard`
  - `frontend/app/(dashboard)/dashboard/page.tsx`
  - `frontend/app/(dashboard)/dashboard/projects/**`
  - `frontend/app/(dashboard)/dashboard/settings/page.tsx`
- `environment workspace`
  - `frontend/app/(dashboard)/dashboard/environments/[id]/page.tsx`
  - `frontend/app/(dashboard)/dashboard/environments/[id]/**`
- `docs / knowledge`
  - `frontend/app/(dashboard)/docs/page.tsx`
  - future help, docs, and structured guidance surfaces

## Dashboard

Purpose: authenticated overview and coordination pages where users scan status, metrics, and next actions.

Required zones:

- Page header with title, context, and one to two top-level actions
- KPI row using `Card`, `Badge`, `ProgressBar`, and `StatusIndicator`
- Primary work area in a two-column desktop grid that collapses to one column
- Recent activity or data section using `Table`, `DataTable`, `Timeline`, or compact cards
- Inline `EmptyState`, `ErrorBanner`, and `NotificationBanner` patterns

Composition rules:

- Prefer `Card` as the default surface container
- Use `Table` or `DataTable` only for real tabular information
- Destructive actions use `Button` danger treatment and stay lower-emphasis than primary actions

Responsive behavior:

- Action rows wrap cleanly
- KPI cards collapse to single-column stacks on mobile
- Tables degrade to cards or lists only when density would otherwise break usability

## Environment Workspace

Purpose: high-focus planning and editor pages that prioritize canvas state, tools, and inspector flows.

Required zones:

- Persistent workspace shell with canvas as the visual primary
- Top command bar for save, run, export, and share
- Left tool rail or asset source panel
- Right inspector or properties panel
- Bottom or side status strip for run state, validation, and simulation feedback

Composition rules:

- Use DS primitives for all controls around the canvas: `Button`, `DropdownMenu`, `Tabs`, `TagInput`, `NumberInput`, `Select`, `Dialog`, `Tooltip`, `ToastProvider`, `ErrorBanner`
- Canvas and editor internals may stay custom, but surrounding control surfaces must come from the DS
- Validation and blocking system feedback uses shared feedback components, not local banners

Responsive behavior:

- Secondary panes collapse into tabs or drawers on smaller screens
- Save and run state remains visible at all times
- Keyboard and inspector workflows cannot rely on hover-only affordances

## Docs / Knowledge

Purpose: structured knowledge, design-system guidance, and product help content.

Required zones:

- Content-first header with title, synopsis, and optional metadata row
- Left nav or section rail when the content set is broad
- Main article column with embedded DS examples, callouts, tables, and code or demo surfaces
- Right-side table of contents for long pages on desktop

Composition rules:

- Use `Card`, `Accordion`, `Tabs`, `Table`, `Badge`, `Tag`, `Tooltip`, `EmptyState`, and `NotificationBanner`
- Examples must render real DS primitives
- Callouts use shared feedback surfaces instead of custom colored boxes

Responsive behavior:

- TOC collapses away first
- Left nav becomes a compact disclosure or dropdown pattern on smaller screens
- Content width stays readable and avoids dashboard-style full-bleed density
