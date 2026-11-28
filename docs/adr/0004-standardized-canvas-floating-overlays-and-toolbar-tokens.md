# 0004. Standardized Canvas Floating Overlays and Toolbar Tokens

DigiRES enforces a strict architectural boundary for toolbar and overlay surfaces: spatial canvas views use semantic token-backed floating pill docks (`variant="dock"`), while dashboard, CRUD, and lab views use flat embedded toolbars (`variant="inline"`), all managed through a unified `<Toolbar>` primitive exported from `@/components/ui`.

## Context

The application previously had conflicting UI/UX styling paradigms:
1. **Spatial & Canvas Overlays**: Components in the environment editor (`floating-canvas-toolbar`, `floating-menu`, `drag-palette`, `suggestion-panel`, `canvas-context-menu`) used hardcoded inline CSS (`#ffffff`, `border: 1px solid rgba(17,24,39,0.06)`, `boxShadow: 'none'`, and manual bezier easing) to aggressively override Design System (DS) overlay styles. This broke theme-switching (dark mode) and bypassed design system governance.
2. **Dashboard & CRUD Toolbars**: Pages across datasets, experiments, and explanation lab used fragmented layout markup, disparate button heights, varying border radii, and ad-hoc constants (`crud-toolbar.tsx`).

We considered three approaches:
1. *Eliminating floating overlays entirely*: Docking all toolbars to fixed perimeter bars on the canvas borders. (Rejected: wasted canvas real estate and hindered map/node exploration).
2. *Allowing unrestricted custom floating styling*: Permitting route-local CSS overrides for canvas tools. (Rejected: caused persistent design drift, broken dark mode, and maintenance overhead).
3. *Standardized semantic floating overlays and a unified `<Toolbar>` primitive*: Retaining detached floating pill docks exclusively for spatial canvas routes while requiring them to strictly consume semantic design tokens (`--surface-0`, `--border-subtle`, `--shadow-toolbar-panel`), paired with a standardized `<Toolbar>` component for all application toolbars. (Adopted).

## Decision

We establish the following rules across the frontend:
- **Spatial Floating Surfaces**: Floating overlay docks are permitted exclusively on spatial canvas pages (`/environments/[id]`) to maximize workspace real estate. They must strictly use semantic tokens (`--surface-0`, `--border-subtle`, `--shadow-toolbar-panel`, `--radius-lg`) with full light/dark theme adaptability. Hardcoded `#ffffff`, `rgba(...)`, or `boxShadow: 'none'` inline style overrides on surfaces are strictly prohibited.
- **Unified Radix `<Toolbar>` Primitive**: All toolbars must be instantiated using the canonical `<Toolbar>` component exported from `@/components/ui` built on `@radix-ui/react-toolbar`, supporting:
  - `variant="dock"`: Detached pill container for floating canvas overlays with Radix roving focus across action buttons.
  - `variant="inline"`: Flat, flexible container for dashboard card headers, table filters, and lab action rows, keeping search/filter form controls in standard DOM tab order and action groups in roving focus.
  - Exported primitives: `<Toolbar>`, `<ToolbarButton>`, `<ToolbarToggleGroup>`, `<ToolbarToggleItem>`, `<ToolbarLink>`, `<ToolbarSeparator>`.
- **Enforcement & Audit**:
  - Automated structural compliance on touched files via `node scan.ts --ds-check --files <touched files>`.
  - Targeted static surface audit ensuring zero module-level color constants (`PANEL_SURFACE = '#ffffff'`) and zero inline `style={{ ... }}` blocks on toolbar and overlay surfaces.

## Consequences

- Spatial editor tools seamlessly participate in the application theme system (supporting dark/light transitions cleanly).
- Eliminates fragmented helper constants (`crud-toolbar.tsx`) and enforces standard WAI-ARIA roving focus across registered toolbar actions.
- Future canvas features cannot introduce bespoke floating styles without conforming to the design system tokens.
