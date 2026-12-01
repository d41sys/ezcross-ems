# DigiRES Frontend Design-System Playbook

## Purpose

This playbook translates the top-level rules in `AGENTS.md` into implementation guidance for engineers and agents working on DigiRES frontend code.

Use this together with the live component reference at `/components` and the page contract in `docs/frontend-page-archetypes.md`.

## Canonical Import Surface

- Always import shared primitives from `@/components/ui`.
- Do not import from `@/components/ui/*` in route files or feature-composition files.
- If a required primitive does not exist yet, add it to the DS first, export it from `@/components/ui`, then consume it through the barrel.

## Forbidden By Default

Outside `frontend/components/ui/**` and `frontend/components/design-system/**`, do not introduce:

- Raw `<button>`
- Raw `<input>`
- Raw `<select>`
- Raw `<dialog>`
- Raw `<table>`
- Hardcoded page-composition tokens that duplicate DS surfaces, text colors, border colors, shadows, or radii
- Third-party UI primitives left unnormalized in production code

## Narrow Exceptions

These are allowed, but must stay explicit:

- DS-internal implementation files under `frontend/components/ui/**`
- DS documentation/support files under `frontend/components/design-system/**`
- FX or shader internals that intentionally own custom rendering
- Rare escape hatches documented with a single-line reason comment:

```ts
// digires-ds-escape: explain why no DigiRES primitive can express this yet
```

Without a reason string, the escape hatch is invalid.

## DS Check Command

Use the package script as the default enforcement hook for the current worktree:

```bash
cd frontend && pnpm ds:check
```

By default, this checks Git-touched frontend source files under `frontend/app`, `frontend/components`, `frontend/hooks`, and `frontend/lib`, including untracked files.

For a narrow review or CI integration, pass an explicit file list:

```bash
node frontend/scan.ts --ds-check --files frontend/app/(dashboard)/dashboard/page.tsx,frontend/components/dashboard/example-panel.tsx
```

The DS check is intended for new and touched frontend files first, not as a one-shot migration gate for every legacy file.

To verify scanner behavior itself, run:

```bash
cd frontend && pnpm test:scan
```

It fails when touched non-DS files contain:

- Direct `@/components/ui/*` imports instead of the barrel
- Raw forbidden controls outside approved DS-internal files
- Hardcoded token-duplication patterns in route and feature-composition files

## Workflow

1. Check `/components` before building UI.
2. Choose the correct page archetype from `docs/frontend-page-archetypes.md`.
3. Compose the page from `@/components/ui`.
4. If the primitive is missing, add it to the DS first.
5. Run the DS check on the touched files before finishing.

## Composition Rules

- Prefer `Card` as the default surface.
- Keep page grammar archetype-driven instead of route-by-route improvisation.
- Use DS feedback components for empty, loading, error, and notification states.
- Keep page-level styling on semantic tokens and DS primitives, not ad hoc local styling systems.

## 2026-09 Unified Grammar (Browser Use-derived)

These rules supersede older guidance below where they conflict.

### Foundations

- One token layer. shadcn names (`bg-background`, `bg-popover`, `bg-muted`, `bg-accent`, `text-muted-foreground`, `border-input`, `ring-ring`, `bg-primary`) alias the DS semantic tokens in `app/globals.css`; `accent` is the neutral hover surface, never the brand colour.
- Dark mode uses the graphite-green neutral ramp `--graphite-950 … --graphite-50` (faint green hue so greys sit with the brand green). No slate/zinc/blue-greys.
- Brand green as a text or icon colour uses `--accent-text` (readable in both themes). `--interactive-primary-bg` is a fill colour only.
- Mono roles (Geist Mono): `text-eyebrow` / `text-eyebrow-sm` for section labels, menu group headings, stat labels and meta chips; `text-numeric` (mono + tabular-nums) for KPI values, prices, energy/power figures, durations and IDs. `cn()` knows these utilities, so pairing them with a text colour is safe.
- Focus is always a ring in the `--ring` colour: controls `focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background`; items inside menus/lists `focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring`; text fields keep a 1px border and a soft halo: `focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20` (danger: `ring-(--danger-solid)/20`). No outline-based focus.
- Press feedback: `active:scale-[0.96]`, 150ms, `motion-reduce` disables it. Disabled: `opacity-50`.
- One elevation only: `shadow-float` (`--app-shadow-float`, a 1–2px hairline lift). `--shadow-sm/md/lg` are aliases of it. It is used only by dialogs (incl. the command palette), sheets, floating canvas toolbars and the switch thumb. Menus, Select, Popover, cards, toasts, tooltips and ToggleGroup pills have no shadow — a soft `--border-default` hairline separates them. The one exception is the account panel (`user-menu.tsx`): it opens 8px under the avatar over the left panel, so it carries `shadow-float` as well as its menu border. No `backdrop-blur`.
- Borders: cards and fields use `--border-default`; hover darkens to `--border-strong`; floating panels use the softer `--border-subtle`.
- Overlay enter/exit animations come from `tw-animate-css`.
- Spacing rhythm (cards, dialogs, panels, pages): 4–6px inside one group (eyebrow→value, title→description, label→control), 16px between groups in a body, 20px between header/body/footer of a dialog, 20px panel padding for cards and 24px for dialogs. Titles use `leading-snug`, body copy `leading-relaxed`; never use `leading-none` on text that can wrap.

### Components (DS v2 inventory — one component per job)

Storybook sidebar order: Foundations → Components (composites) → Primitives (Actions, Inputs, Display, Feedback, Overlays, Navigation) → Charts → Effects → Features → Routes.

- Foundations: `Text` (variant = typographic role, `tone` = colour, `as` = tag; Heading was merged), `Stack` (flex; `columns` switches to grid; Box/Row/Column/Grid/VStack/HStack were merged).
- Control heights: sm `h-9`, default `h-10`, lg `h-11` for Button, Input, Select trigger.
- Button keeps varied radii (default pill, sm/lg rounded, `shape` prop to override); variants default/secondary/outline/ghost/destructive/link are visually distinct; `loading` prop.
- Forms: `input.tsx` holds the whole field family — `Input` (text, password reveal, number `stepper`/`unit` — the −/+ buttons sit 6px from every edge; `label`/`hint`/`error` props render the field for you), `Textarea`, `InputGroup*`, and the anatomy `Field`/`FieldLabel`/`FieldDescription`/`FieldError`/`FieldSet`/`FieldLegend` for other controls. `FormField` and `FormItem`/`FormLabel`/`FormControl` link label, control and messages automatically. `Checkbox` (`indicator` check|dot), `RadioGroup` (solid|outline), `Select` (popper panel = trigger width), `DatePicker`/`DateRangePicker`/`Calendar` (one file; use `toLocalDateString`/`parseLocalDateString`, never `toISOString` for calendar days), `ColorInput`, `FileUpload` (button with a leading upload icon, `icon` to override | dropzone with a faint hover tint) + `useFilePicker` for custom triggers — never a raw `<input type="file">`.
- Display: `Card` is the only card (`interactive` animates a trailing arrow; `selectable`+`selected` shows border + check, never a radio; `CardStat` for mono KPIs; `loading`/`error`/`empty` states). `Avatar` + `AvatarGroup` (names in tooltips) + `AvatarLabel`. `Accordion` (`items` shorthand; variant bordered|separated|plain). `Badge` is display-only (tint + `dot`/`icon`/`mono`/`onRemove`); selectable chips are `ToggleGroup`. `IconTile` has one radius. `Separator` (`variant` solid|strong|dashed|dotted|fade|double|dots, optional `label`). Close (X) buttons on dialogs, sheets, alerts and panels are circular on hover. `InputOTP` shows focus on the whole field, not on a single slot. `PageHeader` replaces hero sections. `Table` keeps the classic look with `numeric` cells.
- Feedback: `Alert` (neutral/info/success/warning/danger, `size` compact, `dismissible`, `action`; ErrorBanner/NotificationBanner were merged), `toast` from `sonner` (rounded-md, hairline, no shadow), `Spinner` (`variant` matrix|orbit|bars|pulse|dots|ring|wave|quad|dual|line|clock|flip), `Progress` (mono value).
- Overlays: every floating panel uses `components/ui/internal/overlay-classes.ts` — panel `rounded-md` with `p-1` and no shadow, items `rounded-xs` with `px-2` on both sides (equal inset on all four sides), `min-h-9`, 1px gap, eyebrow labels; Select marks the chosen item with a brand dot on the right (no tick); shortcuts are plain sans text (e.g. `⌘ Del`), tinted with the item in danger rows; sub-menus open 6px away from their parent. `Select` picks a value; `DropdownMenu` runs actions (items, checkbox toggles, sub-menus) and never holds a value — it has no radio items. `Dialog` (`rounded-lg`) + `ConfirmDialog` (destructive, optional type-to-confirm).
- Navigation: `Tabs` are underline-only and switch page sections; hovering a tab fills a 6px-rounded `--surface-200` surface (Chrome-tab style) and the 2px indicator slides between tabs. Option switches (view mode, interval/cron, forecast/residuals) are `ToggleGroup` — a segmented control (darker track, flat selected pill, sliding indicator). `Toolbar` (search + filters + actions + active-filter chips) and `DataPagination` are the list chrome.
- Charts: ECharts remains the chart engine; `BarList`, `CellMeter`, `TickRuler`, `Treemap` are lightweight illustrations with mono values and grow-in motion.
- Effects (`*-fx.tsx`) share keyframes in `app/globals.css` ("Effects") and assets in `internal/fx.ts`; colours come from tokens, never hex; all honour reduced motion.
- Every component under `frontend/components/**` has a sibling `*.stories.tsx`. Stories run inside `.storybook/harness.tsx` (session, theme, design-system, tooltip and query providers) and mock API calls via `parameters.mockApi`.

## 2026 Dashboard Design Standard

The current product UI is a dense planning tool, not a marketing surface. Future dashboard, editor, visualization, and modal work should follow the component grammar below.

### Tokens And Color

- Use semantic CSS variables from `frontend/app/globals.css`: `--surface-*`, `--text-*`, `--border-*`, `--interactive-*`, `--success-*`, `--danger-*`, `--warning-*`, and `--info-*`.
- Asset/node colors come from the node variables only: `--node-grid`, `--node-pv`, `--node-bess`, `--node-heat-pump`, `--node-boiler`, `--node-elec-demand`, `--node-heat-demand`.
- Use `--shadow-toolbar-panel` for floating editor command bars and compact overlay controls.
- Do not introduce raw palette colors for node identity, primary actions, panel shells, text, or borders. If a new semantic color is needed, add a token first.

### Layout Shell

- Dashboard chrome (ADR 0015, decisions 7 and 8): a 36 px header, then two panes side by side with a 6 px gap and a 10 px window margin. The header (`components/layout/topbar.tsx`) holds the account avatar (`user-menu.tsx`, which also carries the workspace switch), the tabs (`environment-tabs.tsx`: a pinned Home tab, a divider, one tab per open environment, and a plus that leads to `/environments`; Home links to `/dashboard` from a Home page and to the last Home page, `homePath`, from an environment) and icon-only controls: search, datasets, docs, notifications and the AI agent button (`aria-pressed`, filled green while the pane is open). The AI agent button is always rendered and hides itself with `[body:has([data-slot=editor-tools])_&]:hidden` while the editor's tools strip is on the page; there is no path check. The environment pane (a framed canvas, `rounded-xl`, hairline) holds the page. The left panel (`side-nav.tsx`) floats on it 4 px from its edges, only inside an environment's tab (`SideNav` returns null on Home): a 56 px icon rail, or a 240 px list from `lg` when the user opens it; its width is `calc(var(--side-w) - 0.5rem)`, labels are always rendered and clipped by the row, and the foot holds Docs only. The pane sets `--side-w` (0px on Home, 4rem in an environment, 15.5rem with the list open from `lg`). `--side-w` is a registered `@property` length (`globals.css`) and the pane transitions it over 200ms with `--ease-out-soft` (`motion-reduce:transition-none`), so everything that reads it moves with it. Ordinary pages start after it with `pl-(--side-w)`. Home (`dashboard-client.tsx`) is a start page in `max-w-6xl`: the greeting with a line of counts, the environments, then Recent runs beside Scheduled runs. The AI agent pane (`components/agent/agent-drawer.tsx`) stands at its right from `lg`, a quarter of the window and at least 20rem wide (two fifths when expanded), and lies over the page below `lg`; closed, it is gone and the environment pane takes the full width. The environment editor draws its own grid, which fills the whole pane and runs behind the left panel; its floating controls are placed with `left-[calc(var(--side-w,0px)+0.625rem)]`: the action row at `top-3.5`, and the summary card and inspector at `top-14`.
- Main dashboard pages should fill the available height: root page container `flex h-full flex-col`, KPI rows `shrink-0`, primary content `min-h-0 flex-1`, inner lists `overflow-y-auto`.
- Dashboard cards use `rounded-lg`, `border-(--border-subtle)`, `bg-(--surface-light-gray)`, and restrained `shadow-sm` or no elevation. Avoid large floating section cards inside other cards.
- Shared `TableBody` uses `bg-(--surface-light-gray)` for dense data rows; action buttons stay on the ghost variant so the tokenized `--interactive-ghost-hover` state remains visible without changing layout.
- Environment editor pages use floating controls over the canvas: the action row (status, New run, More, Publish) at `absolute top-3.5`, compact icon/text buttons, and panels layered around the canvas below it. The editor's tools are one vertical strip (`editor-dock.tsx`, `EditorDock`) at the left middle, `absolute top-14 bottom-14` with `items-center`, beside the left panel: Components (diagram view only, the `components` prop), Communities, Templates, a divider, then the AI agent button (`aria-pressed`, filled while the pane is open). The strip carries `data-slot="editor-tools"`. The chosen tool's `w-64` panel is `absolute top-0 left-full ml-2`: it hangs from the strip's top and grows down only, with `max-h-[calc(50svh-5rem)]` and its list scrolling inside, so it never rises over the site summary card. `EditorDock` has no `tools` or `style` prop; the page does not render it while the run panel is open or in the network view (and the editor's loading state has none), and the header's AI agent button shows then. `drag-palette.tsx` exports only `PaletteItems`; there is no separate palette toggle.

### Typography

- Dense tool surfaces use small, stable sizes: labels `text-[11px]` or `text-[12px]`, field text `text-[11px]` or `text-[12px]`, card titles `text-[14px]`, editor titles `text-[18px]`.
- Use `font-medium` for labels and list text, `font-semibold` for headers and active values, and `tabular-nums` for numeric values.
- Do not use hero-scale headings inside dashboards, modals, panels, drawers, or editor toolbars.

### Buttons And Toolbars

- Always use the unified Radix-backed `<Toolbar>` component from `@/components/ui` for grouped controls, action bars, and filter strips.
  - **Floating Dock (`variant="dock"`)**: Used exclusively on spatial canvas pages (`/environments/[id]`). Rendered as a detached pill container (`rounded-full`, `bg-(--surface-0)`, `border-(--border-subtle)`, `shadow-[var(--shadow-toolbar-panel)]`) with compact segment insets. Uses Radix roving focus across action buttons. Hardcoded `#ffffff`, `rgba(...)`, or `boxShadow: 'none'` inline style overrides are strictly prohibited.
  - **Inline Toolbar (`variant="inline"`)**: Used in dashboard cards, CRUD tables, and lab headers (`bg-transparent`, flat flex layout, standard control heights, responsive wrapping). Action groups utilize Radix roving focus, while search inputs and filter selects reside in standard DOM tab order.
  - **Exported Subcomponents**: `<Toolbar>`, `<ToolbarButton>`, `<ToolbarToggleGroup>`, `<ToolbarToggleItem>`, `<ToolbarLink>`, `<ToolbarSeparator>`.
- Use `Button` from `@/components/ui` for commands. Icon buttons in the environment editor are `h-8 w-8 rounded-full`, ghost variant, Lucide icon, tooltip, and `aria-label`; ghost actions use the tokenized `--interactive-ghost-hover` surface on hover.
- Primary dashboard actions are rounded full pills, usually `h-8` or `size="sm"`, with active scale (`active:scale-[0.96]`).
- Toolbar text buttons are `h-8 rounded-full px-3 text-[13px] font-medium`; reserve them for persistent, high-frequency commands.
- Dropdown menus, ContextMenu and Select share one panel grammar (`internal/overlay-classes.ts`): panel `rounded-md border p-1`, no shadow; rows `rounded-xs px-2`; hover/selection is the shared sliding highlight; group labels `text-eyebrow`.
- Asset/action dropdown rows use a small icon chip: `h-6 w-6 rounded-sm bg-(--surface-100) text-(--text-muted)`. On row hover/focus, the chip changes to `bg-(--success-surface) text-(--success-foreground)`. Trigger buttons should change only on hover/focus, not merely because a menu is open.
- **Width and radius must match between trigger and panel.** When a `DropdownMenu` acts as a compact field control (e.g. replacing a native `<select>`), the panel must be exactly as wide as the trigger: set `w-(--radix-dropdown-menu-trigger-width) min-w-0` on `DropdownMenuContent` — Radix exposes this CSS variable automatically. The panel is already `rounded-md`, matching field-style triggers.
### Panels And Disclosure

- Shared panel constants live in `frontend/lib/panel-disclosure.ts`. Reuse `MODAL_PANEL_SHELL_CLASS`, `SIDE_PANEL_SHELL_CLASS`, `PANEL_LABEL_CLASS`, `PANEL_FIELD_CLASS`, `PANEL_GROUP_CLASS`, `PANEL_GROUP_INNER_CLASS`, `PANEL_GROUP_TITLE_CLASS`, `PANEL_MORE_BUTTON_CLASS`, and `PANEL_BOTTOM_FADE_CLASS`.
- Compact panel groups use an outer `rounded-md` tinted surface and an inner `rounded-sm` content well. This is the standard for simulation settings, KPI drawers, run config, and properties panels.
- Long panels reveal the first `COLLAPSED_PANEL_VISIBLE_ROWS` rows, then use a More/Less ghost button plus bottom fade. Expanded panels become scrollable; collapsed panels should not reserve unnecessary height.
- Right-side editor panels use `SIDE_PANEL_SHELL_CLASS`, `w-[320px]`, compact row labels, `rounded-sm` fields, and reset expanded state when the selected object changes.

### Forms, Inputs, Selects, And Checkboxes

- Use DS `Input`, `Textarea`, `Select`, and `Button` where possible. If a specialized control must use a native element, keep it inside a local component or document the DS escape.
- Compact fields are `h-7 min-h-7 rounded-sm border-transparent bg-surface-50 px-2 py-1 text-[11px]/text-[12px] text-(--text-soft) shadow-none`.
- Form labels in dense panels are `text-[11px]` or `text-[12px] font-medium/semibold text-(--text-soft)`; modal section labels may use uppercase tracking for grouping.
- Compact modal editors use a restrained split layout when helpful: an optional visual preview pane on `bg-(--surface-0)` and an editor pane on `bg-(--surface-100)`, with `rounded-2xl` modal corners and `rounded-lg bg-(--surface-0) px-3 py-2.5` content wells.
- Dense modal rows are `flex items-center justify-between gap-4 py-1.5`; labels are `text-[12px] font-medium text-(--text-soft)`, and numeric inputs are `h-7 min-h-7 w-32 rounded-sm border-transparent bg-surface-50 px-2 py-1 text-[12px]`.
- Scrollable modal editor panes must use `overscroll-contain`; when content scrolls under a fixed tab/header area, add a small token-colored mask so clipped content keeps the same rounded visual language.
- Select menu items in compact panels keep the command/search hover treatment while staying compact: `rounded-md`, `gap-2`, `py-1.5`, `text-xs`, and a `1px` gap between rows (`mb-px last:mb-0`). Default hover, focus, and checked states use neutral `bg-(--surface-subtle)`; domain-specific menus may opt into a semantic accent override.

### Cards, KPI Tiles, And Empty States

- Dashboard KPI cards are compact, `rounded-lg`, tokenized, and horizontally/vertically balanced. Values use large tabular numerals and semantic status colors only inside KPI cards.
- Environment cards use a top icon, name/type, and footer status/date. Hover changes border and title color to `--interactive-primary-bg`, with a subtle arrow reveal.
- Empty states are inline and quiet: centered icon in a dashed or muted square, one concise title, and one supporting sentence. Do not use oversized illustrated empty states inside operational dashboards.

### Energy Nodes And Canvas

- Node shells are fixed-width (`w-[200px]`) operational cards with `rounded-[15px]`, `bg-surface-0`, transparent borders, and a subtle hover shadow.
- Node icon boxes are `h-7 w-7 rounded-sm`, white icon, `shadow-[inset_0_1px_0_rgba(255,255,255,0.15)]`, and themed by the node CSS variables.
- Node internal specs, status bars, and mini-meters use `rounded-sm bg-surface-50`, compact text, and tabular numbers.
- Palette drag ghosts must visually match node cards: live CSS variable color, 28px icon box, rounded 4px, white background, token-like border and shadow.

### Navigation And Workspace Switcher

- Sidebar nav rows are `h-8`, rounded 8px, compact gaps, Lucide icons, and an active left rail using `--interactive-primary-bg`.
- Collapsed labels and context groups animate via max-width/max-height plus opacity, not layout jumps.
- Workspace switching is in the account panel behind the header's avatar (`user-menu.tsx`: Switch workspace and Manage workspaces). `components/workspace/workspace-switcher.tsx` is no longer used by the app.

### Charts And Visualization

- ECharts options must use `buildVisualizationChartOption` as the base for visualization charts.
- KPI drawers overlay the chart instead of participating in flex layout. The chart remains full width; open/close changes ECharts `grid.right` and lets ECharts animate with `animationDurationUpdate`/`animationEasingUpdate`.
- Chart tooltips use `.digires-chart-tooltip`, append to body, and carry series-specific units. Axis labels should be adaptive for hourly data.

### Loading And Motion

- Route loading for environment editor uses `EnvLoadingBar`; do not recreate full canvas skeletons per route.
- Use `Skeleton` or the `.skeleton` utility for loading blocks. Do not add raw `animate-pulse` in app routes.
- Motion should be short and functional: `duration-150` for hover/active states, `duration-300 ease-in-out` for shell collapse, and existing `animate-fade-in`, `animate-slide-up`, `animate-scale-in` utilities for entry.
- Avoid animating layout width on charts or canvases. Prefer overlays, max-dimension collapse for chrome, and native component animation where available.

## Floating Toolbar Pattern (Canonical Dock Standard)

A bottom-center or top-center pill-shaped dock for canvas tools, with segmented icon groups inside a token-backed pill container.

**Container:**
- `rounded-full`, semantic background `bg-(--surface-0)`, subtle border `border border-(--border-subtle)`
- Tokenized toolbar shadow: `shadow-[var(--shadow-toolbar-panel)]`
- Padding: `p-1.5`, gap between groups: `gap-1.5`
- Centered via `absolute bottom-4 left-1/2 -translate-x-1/2` (or top-4)
- Built with `<Toolbar variant="dock">` from `@/components/ui`

**Segmented groups:**
- Nested inside the pill as `rounded-[12px] bg-(--surface-100) p-0.5` containers
- Each button: `<ToolbarButton>` with `size-8 rounded-full`, ghost variant, `text-(--text-soft)`
- Hover: `hover:bg-(--surface-200) active:scale-90`
- Active (selected) state uses the accent token: solid fill with white icon
- Arrow-key roving focus traversal across registered items

**Components using this pattern:**
- `FloatingCanvasToolbar` — undo/redo group (segmented) + organize grid button
- `EnvironmentEditorToolbar` tabs — Design/Network/Simulate mode switcher using the same pill + segmented grammar
## ActionRail + Expanding Panel Pattern

A vertical icon rail that overlays the corner of an expanding panel. Used for side-panel navigation where the rail is always visible and the panel opens from the corner.

**Rail:**
- Vertical flex column: `flex flex-col gap-1.5 p-1.5`
- Closed: white pill with hairline border (`rounded-full`)
- Open: background dissolves to transparent, border to transparent — buttons sit directly on the panel
- Each button: `size-9` or `size-10`, `rounded-full` at rest
- Active button while closed → solid accent circle with white icon
- Active button while panel is open → accent-tinted square (`rounded-[12px]`, accent tint bg, accent color icon)

**Panel:**
- Anchored to the same corner as the rail, one z-level below the rail
- `rounded-[16px]`, white background, hairline border
- Animates: spring scale from corner, `opacity 520ms ease-out`, `transform 320ms spring`
- Right/left padding (`pr-10` to `pr-14` or `pl-10` to `pl-12`) clears the rail buttons that overlay the panel corner

**Components using this pattern:**
- `EditorDock` — Communities/Templates rail + panel (top-right)
- `DragPalette` — Components rail + panel (top-left)
- `SuggestionPanel` — Network summary dock + suggestions panel (bottom-left)

## Suggestion / Insight Dock Pattern

A bottom-left dock that consolidates network summary stats with a collapsible suggestions panel.

**Always-visible dock:**
- `rounded-full` pill with white background and hairline border
- Compact stats with flat monochrome icons (`size-14`, `text-(--text-soft)`), no colored icon boxes
- Dot separators between stats: `·` at 40% opacity (instead of vertical dividers)
- Suggestions toggle: monochrome lightbulb icon + count + severity dot + chevron in a single click zone

**Expanding panel:**
- Floats above/adjacent to the dock, anchored at the dock's corner
- `rounded-[16px]`, white background, hairline border
- Enter: spring scale-up from corner
- Summary bar inside the panel mirrors the dock at smaller sizes

**Components using this pattern:**
- `SuggestionPanel` — gets `summary={buildingCount, lecCount, totalCapacityKw}`

## Environment Editor Top Toolbar Pattern

A fixed top toolbar using a three-column grid: title/back (left), mode tabs (center), actions (right).

**Title area:**
- `h-8 w-8 rounded-full` back button, ghost variant, `text-(--text-soft)`
- `Heading level={1} size="lg"` for env title with `truncate`
- Status badge using DS `Badge` variants (`success`/`default`/`warning`)

**Mode tabs:**
- `TabsList` using the floating toolbar pill: `rounded-full`, white bg, hairline border, card shadow
- Each `TabsTrigger`: `h-8 w-8 rounded-full p-0`, icon-only
- Active: `bg-brand-600 text-white shadow-sm`
- Inactive: `text-(--text-soft) hover:bg-surface-200`
- Grouped with `gap-0.5`

**Right actions:**
- Two dropdown menus (More + Settings), triggered by `rounded-full` ghost icon buttons
- Publish button: `h-8 rounded-full px-4 text-white` with `<Text size="sm">` label

**Dropdown menus:** use `DropdownMenu`/`ContextMenu` as-is (panel `rounded-md p-1`, no shadow; items `rounded-xs px-2`; one shared sliding highlight; destructive items via the `danger` prop). Never add per-item hover backgrounds.

**Toolbar tooltips:**
- `ToolbarTooltip` component with auto-hide timer (3s)
- `TooltipContent className="shadow-none"` — flat tooltips without shadow

## Docked Palette Pattern

A left-side floating palette combining an icon rail (always visible) with a content panel that expands from the corner.

**Rail button:**
- Fixed position (`fixed left-3 top-16 z-40`), pill container with white bg + hairline border
- Single icon button: `size-9`, centered
- Closed: plain ghost icon, `rounded-full`
- Open: `rounded-[12px]` square with `var(--interactive-selected-bg)` tint and primary accent color

**Panel:**
- Same position anchor as the rail, one z-level below (`z-30`)
- `rounded-lg`, white bg, hairline border
- `pl-10` / `pl-12` padding to clear the overlay rail
- Spring scale animation from `origin-top-left`

**Components using this pattern:**
- `DragPalette` — building/transformer draggable items in a flat list with icon boxes

## Interaction States Reference

| State | Visual | Motion |
|---|---|---|
| Rest | Default surface, no accent | — |
| Hover | Background → `--surface-100` or `--surface-200` | `duration-150 ease-out` |
| Press (active) | `scale-[0.96]` (icon docks may use `scale-90`) | `transition-transform duration-150 ease-out` |
| Selected/Open | Accent fill or accent tint fill | Persists through state changes |
| Disabled | `opacity-50 cursor-not-allowed` | No interactive motion |

## Canvas Close-All Pattern

Clicking the canvas pane dismisses all open floating panels:

- `onPaneClick` on `EnergySystemFlow` fires a `closeAllPanels` callback
- A `panelCloseSignal` counter prop is passed to `DragPalette`, `SuggestionPanel`, `EditorDock`
- Each panel resets its internal expanded state via `useEffect` on signal change
- Store `closeAll()` clears `selectedLecId`/`selectedBuildingId` for LEC/building dialogs

### Feature-code conformance (DS v2 sweep)

- Feature components do not restyle DS primitives: no `className` on `SelectContent`/`SelectItem` for radius, border, background or selected state; no radius/border/shadow overrides on `Card` (use its props); no layout overrides on `TabsList`/`TabsTrigger` (`grid`, `flex-1`, pills).
- Option switches use `ToggleGroup` (e.g. dataset row limit, demo country filter, explanation mode), not rows of `aria-pressed` buttons.
- Hand-rolled panels use `rounded-lg` + `--border-default` like `Card`; dialogs `rounded-lg`. Icon-only close/dismiss (X) buttons are `rounded-full`.
- Inline loading uses `<Spinner variant="ring" size="xs" />`; a spinning `RefreshCw` stays only on refresh actions.
- `Command` keeps its original panel (no own border/shadow; the dialog carries `shadow-float`); its search field shows no focus ring.
- Documented escape hatch: error boundaries (`app/error.tsx`, `app/global-error.tsx`, `components/layout/route-error.tsx`) keep raw `<button>`s so they render during partial hydration.

### Round 7 additions

- **No raw HTML in `components/ui`** (components and stories): text uses `Text` (`as` keeps the tag; `Text as=…` without a `variant` inherits typography like the raw tag, `variant="inherit"` explicitly), actions use `Button` (`variant="bare" size="bare"` for self-styled tiles, rows, day cells, swatches) and links use `Link` (or `Button asChild`). Allowed raw: decorative, text-free shapes (`aria-hidden` dots, bars, rails, icon wrappers), layout containers, semantic table/code/kbd/input elements, Radix primitive parts.
- Cards (`Card`, hand-rolled panels, skeleton/accordion/form cards): `rounded-lg` (14px). Buttons inside a field (stepper, password toggle, `InputGroupButton`) use `rounded-[calc(var(--radius-md)-6px)]` so their hover box stays concentric with the field.
- `Timeline` geometry is derived from CSS variables (`--tl-line`, `--tl-marker`, `--tl-overhang`, `--tl-gap`, `--tl-space`, `--tl-offset`): markers centre on the title line without adding height, rows are one marker apart, rails stop 1/6 marker short of each marker.

- `--surface-hover` (light `color-mix(in oklab, var(--surface-200) 30%, transparent)`, dark 45%) is the one list/row hover wash: FileUpload dropzone, table body rows, interactive `BarList` rows, facet filter rows, compact Timeline rows, `PageHeader` back control. It is translucent so it reads on any surface. The light app chrome (sidebar, topbar: `--page-bg` #f7f7f5) is gray; the page view (`main`, `--surface-bg`) is white. Do not invent per-feature hover tints.
- `Table framed` renders the canonical data table (rounded-md frame, `--border-default`, `--surface-default` header, `h-10` soft heads, `px-4 py-3.5 text-xs` cells — the /forecasting list, 1:1). Heads and cells are `whitespace-nowrap`, so columns size to their content and the frame scrolls sideways when narrow. Prose cells (descriptions, rationale, notes, reasons) use `<TableCell wrap>` (wraps at a 16rem min width); spanning cells (`colSpan > 1`, e.g. empty states) wrap automatically. Only body rows hover (header and footer never do). Callers never pass padding/text/bg/whitespace classes to `TableHead`/`TableCell`/`TableRow`/`TableHeader`; only layout (`text-right`, widths, `sticky`) is allowed.
- `PageHeader back={{ href, label }}` replaces hand-built breadcrumb links: a round outline icon button (tooltip and accessible name "Back to {label}") inline before the title. Header actions render as pills automatically. Array `stats` render as metric cards (`Card` + `CardStat`, `sublabel`/`icon`/`tone`/`testId`); with `loading` they render as `SkeletonStat` cards.
- `Skeleton`: `variant` rectangular/circular/text/pill, `animation` shimmer/pulse/none, on `--surface-200`. Use presets `SkeletonText`, `SkeletonAvatar`, `SkeletonStat`, `SkeletonCard`, `SkeletonTable`, `SkeletonChart` before composing bars by hand.
- `TagInput` chips are `Badge` with `onRemove`; supports `suggestions`, `hint`, `error`, `max` counter, commit on blur.
- `Timeline` variants: default (soft status discs: tinted check/x/warning, spinner while active, dashed pending), numbered, icon (neutral icon disc + status dot), compact (log rows with mono time), card. The rail is continuous with a small gap around each marker; completed segments are accent-tinted. Every variant except `card` has the sliding row hover.
- `ToolbarFacetFilter`: an outline Button trigger with a `ListFilter` icon (override with `icon`) and an active count chip, opening a popover of `Checkbox indicator="none"` rows (filled box, no tick; `<label>` rows, the whole row toggles).
- `BarList variant="rounded"` puts the pill bar behind the label with the value on the right; `square` is the default.
- `Treemap`: hovering/focusing a tile spotlights its group (other groups fade and desaturate) and a tone-coloured group frame glides between groups; a detail card (name, rank, value, share bar, group) follows the pointer and flips at the edges; large tiles lead with their share as a figure; arrow keys move focus to the nearest tile. Tiles reveal once with a staggered clip-path wipe.
- `Alert` `action`: buttons in the slot render as text in the alert colour (no border or fill) and get a faux-bold text-shadow on hover (no width change, so nothing reflows).
- `Pagination` / `DataPagination`: page buttons carry no fill of their own; a current-page frame slides when the page changes and a hover wash glides between buttons.
- `Calendar` (DatePicker): the day hover is a sliding box in the calendar root; day buttons keep only their selected/range fills.
- `Tabs`: the Chrome-style hover surface is a sliding highlight inside `TabsList` (inset 4px top / 6px bottom so the underline stays clear).
- Storybook: the toolbar theme is forced, so `.storybook/harness.tsx` mirrors in-story theme switches (ThemeToggle) back into the `theme` global.
- `Command`: panel `rounded-md`, rows `min-h-10 px-2.5 rounded-sm`. `CommandSeparator` is an inset fading hairline.
- **Sliding highlight** (`components/ui/internal/sliding-highlight.tsx`): every list surface uses one hover/selection box that glides between rows instead of per-row backgrounds — DropdownMenu, ContextMenu (and their sub-menus), Select, Command, ToolbarFacetFilter, Table body rows, clickable BarList rows, Timeline rows (all but card), Tabs, Pagination, Calendar days. Attribute-driven lists pass `active` (`MENU_ACTIVE` = `[data-highlighted]` or an open sub-trigger; cmdk `data-selected`); pointer-driven lists pass `items`. The container is `relative isolate` and the box renders first at `z-index:-1`, so rows (and selected-row tints) paint above it. Rows must not add their own hover/focus background (`data-[highlighted]:bg-*`, `focus:bg-*`, `hover:bg-*`); danger items set `data-variant="danger"` and the box turns `--danger-surface`. It jumps on first show and on resize, slides otherwise, and never animates under reduced motion. A lone body row (e.g. an empty state) gets no hover.

### Feature batch 1 (2026-09)

- `Link` has an `animation` prop: `grow` (default underline from the left), `slide`, `center`, `highlight` (accent-surface sweep), `arrow` (trailing arrow nudges), `none`. All are CSS transitions with a static reduced-motion state.
- `Command` owns the palette chrome: `CommandItem` takes `icon`/`description`, `CommandFooter` renders the ↑↓ / ↵ / Esc hint row, and `CommandDialog` draws its own round X centred on the 44px search row. `components/command-palette` only wires routes, theme and the ⌘K provider.
- `DialogContent` has `showCloseButton` (default true); dialogs that draw their own close control pass `false` instead of hiding the X with selectors.
- Dashboard: one `DashboardClient` (DashboardOverview merged, DashboardHome deleted). Its loading skeleton shares `DASHBOARD_LAYOUT` with the loaded page so the grid does not jump.
- Datasets: one feature — `DatasetsClient` (KPIs + list), `DatasetTable` (Toolbar, table/card `ToggleGroup`), `DatasetUploadDialog` (the only upload flow, `FileUpload` inside) and `DatasetGridEditor` (Sheet with metadata fields + preview grid). `csv-upload`, `dataset-upload-zone`, `dataset-edit-panel` and `datasets-page-client` were removed.
- `IsometricBuilding` renders through `@elchininet/isometric` (loaded client-side); no hand-written SVG paths.
- Auth pages: one centred white card (`AuthShell`) on the canvas; the form shares the card surface.

### Feature batch 2 — waves 1–2 (2026-09)

- Shared pieces instead of per-feature copies: `Badge status` (one status → tone/dot/spinner mapping; StatusBadge was merged into Badge), `Legend` (dot/square/line/dashed + mono values), `@/lib/formatters` (date, relative time, duration, power, energy, percent, currency, number). Never add a local `formatDate`/`statusVariant`/legend again.
- Motion lives in `components/ui` only (`FadeIn`, `StaggerList`, `StaggerItem`, `PageScrollArea`, `CountFx`); `components/motion` is gone. Pages do not fade in or out on navigation: the old page was held for 250 ms before the new one showed.
- Layout: `DashboardPageShell` + `PageSection` (one file) and `DashboardLoadingShell` + `RouteLoadingShell` (one file).
- Storybook: each feature has ONE story file `components/<feature>/<feature>.stories.tsx` (`Features/<Feature>`, story `Overview`, at most two extra stories for states that cannot share a page). The per-component-story rule no longer applies to consolidated features (layout, workspace, notifications, settings, schedules, library, simulations, finance, marketing so far).
- Library reuses the dataset feature (`DatasetTable`/`DatasetUploadDialog`/`DatasetGridEditor` with `upload`/`loadPreview`/`readOnly` props for the workspace-scoped `/library/datasets` endpoints); Library and Simulations share `SimulationsTable`.
- Agent transcript: user turns are chat bubbles, assistant turns are full-width document content. Tool calls render as `ToolExecCard` (real tool name + JSON arguments/result, measured duration, user-safe error code only). Plan revisions show the server-computed diff (`plan.diff`) in `FileDiffCard`. A "Thought for Xs" row appears only when the provider returns a sanitised reasoning summary; raw reasoning is never shown.

### Feature batch 2 — wave 3 + review fixes (2026-09)

- `Badge status="…"` is the only status chip (canonical statuses + API aliases like `in_progress`, `error`, `active`); `statusToBadgeVariant` stays only for tone lookups.
- `DialogBody` keeps a 4px inset gutter so 3px focus halos on edge-to-edge fields are never clipped; don't wrap fields in `overflow-hidden` containers.
- `TabsContent` slides in from the side of the chosen tab (framer-motion, 220ms, off under reduced motion). The panel element itself animates (`asChild`), so layout classes on `TabsContent` keep working. `<Tabs orientation="vertical">` is the side-rail variant (Settings): the active row's surface glides between rows and panels enter on the y axis — don't restyle a horizontal `TabsList` into a rail.
- `formatDuration` renders sub-second values as `N ms`.
- Polymorphic `as` props use `AsElement` (`components/ui/internal/polymorphic.ts`, HTML tags only), not `React.ElementType`, because `@react-three/fiber` widens JSX intrinsic elements. DS primitives never render components or three.js elements through `as`.
- Story tests run with motion off (`.storybook/vitest.setup.ts`: framer-motion `skipAnimations` plus zero CSS animation/transition durations for Radix `animate-in`); plays assert end states without waiting on entrances. Heavy lazy deps (three, R3F, drei, zod, framer-motion) are pre-bundled via `optimizeDeps` in `.storybook/main.ts` and the storybook vitest project, so a cold cache doesn't re-optimise mid-run.
- Global focus ring skips overlay containers (`role=menu|listbox|dialog|alertdialog`): Radix focuses the container on open, which isn't a user focus target.
- Redirect-only legacy routes live in `next.config.mjs` `redirects()`, not as `page.tsx` shims (a route page would need its own `loading.tsx`).
- `ChartCard` (components/charts) is the one chart container: `title`, `description`, `actions` (was `toolbar`), `legend`, `height`, `loading`/`error`+`onRetry`/`empty`.
- Building preview: Kenney City Kit building models (CC0, see `public/models/buildings/LICENSE.txt`) rendered with `@react-three/fiber`, lazy-loaded, with PNG fallbacks. Site assets are procedural (`building-panel/site-props.tsx`): PV on the roof plane, lattice pylon for the grid, heat pump / battery / boiler / EV post against the facade. No flow lines; hover shows a DOM card clamped inside the canvas. Heat pumps show COP, never a percentage.
- Charts: `components/charts/**` is the single chart + visualization folder (`Features/Charts & Visualization`). Every time-series chart renders through `EnergyTimeSeriesChart` (synced from `dev`; forecast bands via the `forecast-series` preset); bar/heatmap/scatter/sankey stay on `EChartsBase`, all inside `ChartCard`. Grid and Battery are net lines (+ import / − export, + charging / − discharging).
- Rule: content revealed by a control (Switch, ToggleGroup, Checkbox, Select value, show-more button) always sits in `Collapse`; `lazy` mounts on first open, `scrollIntoViewOnOpen` brings the opened block into view (agent disclosures).
- `Collapse` (`components/ui/collapse.tsx`) is the one height reveal for content a switch/toggle/select shows or hides (grid-rows 0fr→1fr + fade, 220ms, `inert` when closed). Put spacing on `innerClassName`, not on the collapsing box.
- `PageHeader back={{ href, label }}` renders detail pages as one inline row "(←) title" (+ optional badge; description below, aligned with the title). Every page uses PageHeader inside `DashboardPageShell`; no hand-rolled headers or extra padding. Route `loading.tsx` files render inside the same shell: `ResultsLoadingShell` (run results) and `FormLoadingShell` (create/edit workbenches) from `@/components/layout`.
- Every `Table` is its own scroll area (`maxHeightClassName`, default `max-h-[min(70dvh,40rem)]`) with the header pinned on an opaque base; a table shorter than the cap looks unchanged. Tables never draw a vertical scrollbar (rows still scroll); a table wider than its box shows a thin horizontal one (`scrollbar-x-only`). Small tables inside a panel that already scrolls (sheets, drawers) pass `scrollable={false}`: no height cap, no sticky header, sideways scroll only. `stickyHeader={false}` is only for tables that must grow with the page. Never wrap a `Table` in another `overflow-auto` box to cap its height — the inner container would swallow the sticky header.
- `TimePicker` (in `date-picker.tsx`) is the only time input: popover with hour and minute columns, `HH:mm` value, `minuteStep` (default 5). No native `type="time"` inputs.
- `Dialog size="2xl"` is for data viewers (full tables); use it instead of squeezing a table into a narrow side `Sheet`. The Data and Docs panels (`SidePanels`) are the exception: wide sheets (`max-w-3xl` / `max-w-4xl`) that hold a whole former page.
- The page scroll container (`PageScrollArea`) uses native scrolling; do not add eased wheel scrolling that delays the user's input.
- `Dialog` fades and scales in place (150 ms). Do not add `slide-in-from-*` to an element centred with `translate-x/y-[-50%]`: the slide adds to the centring and the dialog flies in from a corner.
- Topbar controls share one height (32px) and one sliding hover box; sidebar keeps the original 3px pill, which slides between rows (framer-motion layoutId).
- Menu width rule: every Select / DropdownMenu panel is at least as wide as its trigger and grows to fit its longest item (`w-max min-w-(trigger) max-w-[min(32rem,100vw-2rem)]`, items `whitespace-nowrap`). Never set a fixed `w-*` on menu content; use `min-w-*` when a floor is needed.
- ToggleGroup: the selected pill slides between items (single mode) and a shared hover surface glides between the unselected items, same motion as Tabs.
- Explanation-lab blocks load through `useExplanationBlocks` (404 = absent block → empty state) (loading / error + retry / empty are distinct states).
- `formatTime` (24h, en-GB) joins `@/lib/formatters`.
- Agent: plans are approved (Approve → approve-and-run endpoint); changes are requested by simply prompting again. Tool calls render as accordion rows by default.
- Story consolidation must keep every `play` interaction (as its own story or as Overview steps).

## Charts: one time-series chart

- Every time-series line chart is `EnergyTimeSeriesChart` (the dev-branch chart: rounded steps, Day / All days, legend with live values). No other line-chart component for time series.
- It has two additive series kinds on top of dev: `kind: 'bar'` (one bar per sample from the zero line, `negativeColor` for values below zero — e.g. forecast error) and `lower` (the series is a shaded band between `lower` and `values` — prediction intervals). Missing bounds leave a gap in the band.
- Forecast views build their series with `forecastSeries()`: actual solid, forecast dashed, P10–P90 as one band in the forecast hue (never two lines), and `error: true` for error bars.

## Logo

- `DigiresLogo` renders the designer artwork (`public/brand/digires.svg`, `digires-full.svg`, `digires-wordmark.svg`) inlined via `components/layout/digires-logo-art.tsx`. The ink "Digi" is `currentColor`, so the logo follows light/dark; greens stay brand. `app/icon.svg` is the mark.
