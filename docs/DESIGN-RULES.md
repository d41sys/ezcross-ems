# Design Rules — ezcross-ems (DigiRES)

Authoritative UI & Design System rules for every human and coding agent touching `frontend/`. These rules extend [DESIGN.md](../DESIGN.md) ("The Planning Workbench") and combine our project standards with Hallmark anti-slop gates.

---

## 1. Design System Components Only — Zero Raw Controls

- **NEVER** use raw HTML `<button>`, `<input>`, `<select>`, `<textarea>`, or `<table>` outside `frontend/components/ui/`.
- **NEVER** use native browser widgets disguised inside `<Input>`: `type="date"`, `type="time"`, `type="datetime-local"`, `type="color"`, and `type="range"` are banned outside `components/ui/`.
- Always reuse the canonical `@/components/ui` primitives:
  - Actions: `Button`, `Link`, `DropdownMenu`, `ToggleGroup`
  - Inputs: `Input`, `Textarea`, `Select`, `Checkbox`, `Switch`, `RadioGroup`, `DatePicker`, `DateRangePicker`, `TimePicker`, `ColorInput`, `Slider`, `TagInput`, `FileUpload`
  - Structure & Feedback: `Card`, `CardStat`, `PageHeader`, `ChartCard`, `Table`, `Tabs`, `Badge`, `Alert`, `EmptyState`, `Dialog`, `ConfirmDialog`, `Skeleton`, `SkeletonTable`, `Spinner`
- If a pattern repeats across 2+ screens, extract or upgrade a shared primitive in `frontend/components/ui/` rather than duplicating local styling.

---

## 2. Canonical Workbench Page Anatomy (`/forecasting` & `/optimization` Standard)

Every signed-in page MUST follow the exact visual anatomy of `/forecasting`, `/optimization`, `/optimization/run/[runId]`, `/dashboard/library/datasets`, and `/dashboard/library/forecasting-algorithms`:

- **Dotted canvas + tight inset:** Use `DashboardPageShell` (`look-grid min-h-full bg-(--surface-canvas) p-2.5` with `flex w-full flex-col gap-3` — `10px` outer canvas inset, `12px` card-to-card rhythm). Never give individual studios arbitrary `max-w-7xl` / `p-6` / `gap-6` wrappers.
- **Clean Header Card — NO eyebrows, NO multi-line descriptions:** Every page header sits inside a white `rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none` card wrapping `<PageHeader size="sm" ... />`:
  - **Zero `eyebrow`** above the title.
  - **Short Sentence-case title** (`16px` semibold, e.g. `Structured tariffs`, `Analytics workbench`, `Forecasting algorithms`).
  - **One crisp single-line description** (≤ 95 chars, plain English, no acronym soup).
  - **Compact `h-8 rounded-[7px] px-3 text-xs` actions** on the right.
  - **Colored-dot KPI stats** (`tone: 'blue' | 'success' | 'warning' | 'violet' | 'danger'`) with `sublabel` inside the hairline-split `stats` card.
- **Integrated Page Tabs & Hairline Section Cards:** Top-level page tabs sit **inside the bottom of the white header card** separated by `mt-3 border-t border-(--border-subtle) pt-2.5` (exact `/optimization/run/[runId]` pattern) — never as a disconnected 3rd card floating on dots. Content cards use `rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none` with compact hairline-divided `CardHeader` (`px-4 py-3`, `13px` semibold `CardTitle`) and `p-4` `CardContent`.
- **No redundant top-level breadcrumbs:** Top-level routes (`/forecasting`, `/optimization`, `/dashboard/<page>`) start flush `10px` below the tab bar with no floating `Dashboard > Page` strip. Deep sub-pages use `PageHeader back={...}` or `Breadcrumb`.
- **Route naming:** Every route segment under `/dashboard/*` MUST have a human-readable title-case entry in `frontend/components/layout/breadcrumb.tsx`.

---

## 3. Forms & Dialog Layout Discipline

- **Horizontal input alignment:** In multi-column form rows (`grid-cols-2`, `grid-cols-3`, `grid-cols-4`), every `FieldLabel` MUST stay single-line (`whitespace-nowrap` or concise wording) so all sibling inputs share the exact same vertical baseline.
- **One header row for repeating rows:** Editable multi-row lists (e.g., Time-of-Use windows, tariff rules) MUST render **one** column header row above the list — never repeat `<FieldLabel>` on every row.
- **No browser number spinners:** `<Input type="number">` hides native OS spinner arrows (`[appearance:textfield]`). Use `<Input type="number" stepper />` when +/- step buttons are required.
- **Selectable checkbox/radio rows:** Multi-option lists (e.g., webhook events, scopes) MUST use interactive bordered rows (`rounded-lg border px-3 py-2.5`) with a human-readable label and optional muted mono code tag — never unstyled raw text stacked beside checkboxes.
- **Dialog footers:** Always separate `DialogFooter` with a hairline rule (`border-t border-(--border-subtle)`) and use consistent `size="sm"` buttons.
- **No duplicate primary CTAs:** Never show two identical primary action buttons (e.g., two `Run labelled sample` buttons) simultaneously on the same screen.

---

## 4. Symmetric Concentric Insets (`<Kbd>`, Chips, Close Buttons, Steppers)

Whenever a nested bordered element (`<Kbd>`, icon button, close `×`, stepper button, segmented thumb) sits inside a bordered outer control, its outer-edge padding MUST match its top/bottom inset, and its corner radius MUST stay concentric (`innerRadius = outerRadius - border - inset`):

- `h-7` (`28px`, `26px` inner) + `h-5` (`20px`) child → **`3px` top, bottom, and outer side** (`pr-[3px]` / `p-[3px]`, `rounded-[3px]`). Examples: TopBar `Search… ⌘K`, open tab close `×`, default `Input` stepper, `InputGroupAddon` with `<Kbd>` or `<button>`.
- `h-8` (`32px`, `30px` inner) + `h-5` (`20px`) child → **`5px` top, bottom, and outer side** (`pr-[5px]`, `rounded-[3px]`). Examples: `ConfirmDialog` footer buttons, `TabLauncher` `All studios… ⌘K` row.
- `TagInput` container → uniform `p-[5px]` on all four sides.
- `ToggleGroup` → uniform `p-[2px]`, `gap-[2px]`, `rounded-[9px]` outer / `rounded-[6px]` inner.

---

## 5. Buttons Never Underline on Hover

- Button-styled links (`<Button asChild><Link animation="none">`) MUST NEVER display an underline on hover or focus. Underlines are reserved exclusively for inline prose links.
- Both `Button` (`no-underline` + suppressing `[data-slot=link-label]` underline) and callers (`animation="none"`) enforce this.

---

## 6. Framed Rounded Tables with `tabular-nums`

- Every `<Table>` MUST render with rounded corners (`framed = true` default: `rounded-[9px] border border-(--border-subtle) bg-(--surface-bg)`) and clipped header corners so `<thead>` never produces sharp 90° edges.
- Every numeric table cell and KPI figure MUST use `tabular-nums` (`Be Vietnam Pro` with `tnum` per `DESIGN.md`, never ad-hoc `font-mono` KPI cards). Right-align numeric columns (`<TableHead numeric>`).

---

## 7. Faded Scrolling Everywhere

- All scrollable containers — vertical page viewports (`PageScrollArea`), horizontal tab bars (`TabsList`), open tab strips (`EnvironmentTabs`), and scrollable tables (`Table`) — MUST use dynamic `mask-image: linear-gradient(...)` edge fades (`20px`) whenever content extends past the visible edge. Never hard-clip overflowing tabs or tables without a fade cue.

---

## 8. Animated Data Fetches & Calm Motion

- Every interactive data fetch (`Fetch Prices`, `Run`, `Evaluate`) MUST provide smooth, legible feedback:
  1. Top indeterminate progress bar or spinning button icon while loading.
  2. `SkeletonTable` / `ChartCard loading` placeholders instead of abrupt blank jumps.
  3. Subtle `FadeIn` entrance (`distance <= 8px`, `duration <= 0.22s`) when new data renders.
- Always respect `prefers-reduced-motion` (`useReducedMotion()` / `motion-reduce:animate-none`).
- Never use `transition-all`, uniform `hover:scale-*`, or bounce/overshoot easings on UI state changes. Animate `transform` and `opacity` only.

---

## 9. Design System Charts — Locked `DESIGN.md` Palette

- All charts MUST use `EChartsBase` + `useChartTheme()` (or `EnergyTimeSeriesChart`) backed by `DESIGN.md`'s locked palette:
  - Primary / Controlled EMS: `#0B6E3B` (`--interactive-primary-bg`, `#17A957` in dark)
  - Grid / Baseline: `#4e79a7` (`--series-grid`)
  - PV Generation: `#e0a912` (`--series-pv`)
  - Base Load / Danger: `#e15759` (`--series-load`)
  - Battery / Savings: `#59a14f` (`--series-battery`)
  - SoC / Secondary: `#b07aa1` (`--series-soc`)
- **Never** default charts to bright AI-indigo (`#6366f1`) or neon violet, and **never** hardcode arbitrary hex colors outside `DESIGN.md` tokens in chart components.
- Always reserve vertical headroom (`grid.top >= 44` when legend is at `top: 0`, `grid.top >= 64` for multi-line legends, `yAxis.nameGap >= 14`) so Y-axis titles NEVER overlap legends.

---

## 10. `CardStat`, `Badge`, `Text`, and Split-Column Hygiene

- **`CardStat` padding:** Always render `CardStat` inside `PageHeader stats`, `<CardContent>`, or directly inside `<Card>` (which guarantees `p-4` on direct `[data-slot=card-stat]` children). Never allow KPI text to touch card borders.
- **`Badge` layout:** Badges are single-line (`whitespace-nowrap`) with inline horizontal icon + text (`inline-flex items-center gap-1.5`). Never wrap pills onto two lines, never stack icons over text, and never repeat the same provenance pill (`Sample preset`) more than once per screen.
- **Block captions:** Helper/description copy beneath inline controls (`ToggleGroup`, `Badge`) MUST use `<Text as="p">` (never bare inline `<Text variant="caption">`).
- **Balanced split layouts:** Two-column workbenches MUST use `items-start`, matching `<Card>` surfaces on both sides, and `EmptyState variant="plain" size="compact"` so an empty side never stretches into an oversized dead column.

---

## 11. Discoverability & Navigation Discipline

- No user-facing page may be orphaned. Every route under `/dashboard/*` MUST be registered in `CommandPalette` (`⌘K`), and high-frequency core planner workflows belong in `TabLauncher` (`+`).
- Prefer adding new capabilities as cohesive tabs inside existing Environment or Workbench flows rather than multiplying standalone pages with copy-pasted boilerplate.

---

## 12. Hallmark Anti-Slop & Mobile Verification Gate (`375px`–`1920px`)

Every UI PR MUST pass these Hallmark checks before merge:

1. **Root overflow:** `html` and `body` use `overflow-x: clip` (never `overflow-x: hidden`), with `0px` horizontal overflow at `375px`, `768px`, `1280px`, and `1440px`.
2. **No two-line clickable text:** Buttons, tabs, breadcrumbs, and nav links stay single-line (`whitespace-nowrap`). Select triggers use `min-w-0 truncate` with `gap-2` so labels never collide with chevrons.
3. **Honest, domain-native copy:** Zero invented metrics; zero leaked internal IDs (`P11`–`P19`, `ADR 0003`, `O1 target`, raw enum names like `price_v2g`, raw floating-point residuals in subtitles).
4. **Visual purity:** Zero italic headings, zero purple gradients, zero emoji icons, zero mixed icon libraries (Solar/Workbench icons from `@/components/ui` only), zero card-in-card nesting, zero fake window chrome.
5. **Live verification:** Run the built app against real local Postgres and inspect desktop (`1440×900`) and mobile (`375×812`) screenshots with `0` console errors, `0` page errors, and `0` HTTP 4xx/5xx responses.
