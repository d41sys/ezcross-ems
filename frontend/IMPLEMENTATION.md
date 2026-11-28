# DigiRES — Experiments redesign: implementation spec

**Status:** ready to implement. This document plus `spec/` is the complete handoff — you should not need the prototype or the chat transcripts to build it.

**Source of truth:** `project/Experiments Wireframes.dc.html` (the approved prototype, 1440px desktop) and the design system at `project/_ds/modernist-f5d4626e-ca1e-4ae6-ae72-d1dbfa398197/`. Where this document and the prototype disagree, the prototype wins — but every value here was transcribed from it directly.

**Scope decided with the requester:**
- Deliverable is this spec, to be implemented on another machine against the real DigiRES frontend.
- Visual layer follows **the existing codebase's conventions** (see §3 — the one assumption to verify before you start).
- Behaviour is **full prototype parity**: every interaction works against local fixtures, no backend.

---

## Contents

| § | |
|---|---|
| 1 | [Product context](#1-product-context) |
| 2 | [Guardrails — directions already rejected](#2-guardrails--directions-already-rejected) |
| 3 | [Stack, placement, and the one open assumption](#3-stack-placement-and-the-one-open-assumption) |
| 4 | [Visual system](#4-visual-system) |
| 5 | [Information architecture & state](#5-information-architecture--state) |
| 6 | [Screen A — Experiments list](#6-screen-a--experiments-list) |
| 7 | [Screen B — Setup (the main screen)](#7-screen-b--setup-the-main-screen) |
| 8 | [Screen C — Results](#8-screen-c--results) |
| 9 | [Screen D — Compare runs](#9-screen-d--compare-runs) |
| 10 | [Shared components](#10-shared-components) |
| 11 | [Icons](#11-icons) |
| 12 | [The locator map](#12-the-locator-map) |
| 13 | [Bugs already fixed — do not reintroduce](#13-bugs-already-fixed--do-not-reintroduce) |
| 14 | [Accessibility](#14-accessibility) |
| 15 | [Build order](#15-build-order) |
| 16 | [Acceptance checklist](#16-acceptance-checklist) |
| 17 | [Open questions](#17-open-questions) |

Companion files:

| File | What it is |
|---|---|
| `spec/fixtures.ts` | All data, typed and portable. Copy into the app as-is. |
| `spec/charts.tsx` | Every chart as a React component, SVG coordinates transcribed verbatim. |
| `spec/modernist-tokens.css` | The design system's token sheet + component classes (copy of `styles.css`). |
| `spec/site-map.html` | The d3 locator map, embedded via `<iframe>`. Ships as a static file. |

---

## 1. Product context

DigiRES is an energy-management platform built around **Flexibility-as-a-Service**: an Internet-of-Energy layer pools multi-energy assets (PV, BESS, EV chargers, thermal storage, heat pumps, CHP) across building → neighbourhood → district scales and day-ahead → real-time horizons, for forecasting, aggregation, EMS optimisation and flexibility-market participation.

**"Experiments" is where a user configures and runs one of those jobs against a demonstration site.** The model the design settled on, after several wrong turns:

> A demonstrator (Befo Factory, Innova Office, Three Households, CTH Campus, Bengtsfors, Open Thor) has a largely **fixed** physical configuration. The user picks the site, adjusts a small number of grounded knobs inside its hierarchy, and runs an **optimisation**. Forecasting is a *sub-step* that happens where the data is — on an asset or a building's demand — not a separate mode.

Three structural rules that the whole design hangs off:

1. **The hierarchy is `Environment → Aggregator → Building → Asset`.** The aggregator is a real node fixed by the use case (Centrica), sitting above buildings. When a site has no aggregator (Bengtsfors) the node is absent and buildings attach directly to the environment.
2. **Metered assets get data; controllable devices get constraints.** PV has a historical series, so it gets data-source tabs (Historical / API / File / Forecast). A battery, EV charger, heat pump, CHP or thermal store has *no history* — it's driven by the optimiser — so it gets **operating constraints** instead (SoC limits, charge/discharge power, COP, min load, ramp…). This distinction is load-bearing; see `isMetered()` in `spec/fixtures.ts`.
3. **Optimisation is the endgame; the objective drives the KPIs.** There is no separate KPI picker — choosing the objective (self-utilisation / cost / peak / CO₂) rewrites the four headline numbers. The objective is **single-select by design**: one primary target, the rest report as KPIs.

Terminology to keep: "environment" (not "site" in UI copy — though `site` is fine as an identifier), "demonstration environment", "carriers", "dispatch", "value-stacking", "IoE gateway", "self-utilisation".

---

## 2. Guardrails — directions already rejected

The design went through eight rounds of revision. Do not reintroduce any of these — each was explicitly rejected by the user.

| Rejected | Why | What replaced it |
|---|---|---|
| The 8-step full-screen wizard (Type → Dataset → Environment → Scope → Building → Engine → Algorithms → KPIs) | Too much config, too many steps | One page, inline controls, hierarchy tree |
| Landing page with hero band, status badges, stat cards, full experiments table | "shows everything at once" | Compact header + tight list |
| Use-case cards as the entry point ("Demand forecasting", "Battery dispatch", "Community flexibility", "Custom") | The real model is site-first with fixed config, not use-case-first | Environment dropdown |
| A left navigation rail inside this feature | The app already owns a sidebar (Dashboard, Experiments, …); a second rail competes with it | This is a **content pane**. It renders inside the existing app shell. |
| Engine/models as their own top-level tab | Engine ≠ environment, but it also doesn't deserve a tab | Optimisation settings live in the right run panel; forecasting settings live on the Forecast tab where you actually forecast |
| Aggregator as a market toggle in the run sidebar | Didn't make sense there | Aggregator is a tree node between environment and buildings |
| Separate results tabs for Control schedule / Data & system / Log | Fragmented | All merged into **Overview** under an "Operations" divider |
| Compare-runs living inside a single run's result page | "putting unrelated things in the wrong place" | **Compare is its own view**, reached from the Experiments list |
| A two-run delta table ("+/− vs baseline") | Too weak | Multi-run comparison: N runs, best-per-metric highlighting, overlay chart |
| Upload slot for the building photo | Not needed | Fixed built-in illustration (a Lucide-style building glyph in a 130×96 frame) |
| Sketch/wireframe aesthetic, scattered canvas of options | "really bad", "too sporadic" | One cohesive page in the Modernist system |
| A "This run · Three Households · 3 bldgs · TiDE → MILP · cost" recap line above the config | Not needed | Removed |

---

## 3. Stack, placement, and the one open assumption

### What was agreed

Build it **the same way the current codebase builds things.** The requester's instruction was "same to current codespace" — so the existing DigiRES frontend's stack and conventions win over anything the prototype does structurally.

From the original brief, that codebase is **Next.js 14 (App Router), TypeScript, Tailwind, a shadcn/ui-style design system, light + dark mode.**

> ### ⚠️ Verify before writing code
> Confirm on the target machine, in this order:
> 1. `package.json` — Next version, Tailwind, `class-variance-authority` / `tailwind-merge` (shadcn's tells).
> 2. `components/ui/` — which shadcn primitives already exist (Card, Badge, Button, Select, Slider, Accordion, ToggleGroup, Table, Tabs, Tooltip, Progress, Toast?).
> 3. `tailwind.config.*` + `globals.css` — the existing token names and dark-mode strategy (`class` vs `media`).
> 4. Where the current Experiments feature lives, and what the app shell/sidebar renders around it.
>
> Then follow those conventions. Everything in §4 below is a *visual target*, expressed in the design system's variables; translate it into the app's own token names rather than importing a second styling system.

### Suggested placement

```
app/(app)/experiments/
  page.tsx                    # Screen A — list
  compare/page.tsx            # Screen D — compare
  new/page.tsx                # Screen B — setup
  [runId]/page.tsx            # Screen C — results
components/experiments/
  ExperimentsList.tsx
  setup/
    SetupPage.tsx             # owns the 3-column grid + config state
    ReadinessBanner.tsx
    StructureTree.tsx
    config/
      EnvironmentConfig.tsx
      AggregatorConfig.tsx
      BuildingConfig.tsx
      MeteredAssetConfig.tsx  # PV — data-source tabs
      ControlAssetConfig.tsx  # BESS/EV/HP/CHP/thermal — constraints
      DataSourceTabs.tsx
      ForecastPanel.tsx       # model, uncertainty, run button, inline review
    RunPanel.tsx              # map → numbers → optimisation → run
  results/
    ResultsPage.tsx
    OverviewTab.tsx
    OperationsSection.tsx
    ExplainabilityTab.tsx
  compare/CompareView.tsx
  shared/
    LocatorMap.tsx            # iframe wrapper
    KpiTile.tsx
    BarRow.tsx
    Heatmap.tsx
    charts.tsx                # from spec/
lib/experiments/
  fixtures.ts                 # from spec/
  selectors.ts                # if you split the derived helpers out
public/experiments/site-map.html
```

**Routing note:** the prototype is a single component with a `view` state (`'list' | 'setup' | 'results' | 'compare'`). Real routes are better — but see §5 for the state that must survive navigation, and the one place where the prototype's in-memory behaviour needs a decision.

---

## 4. Visual system

The design is built in **Modernist**: flat, architectural, Archivo throughout, near-mono red-on-light, **zero corner radius**, strong 2px rules, no shadows beyond subtle. The prototype uses the design system's `styles.css` classes (`.btn`, `.seg`, `.tag`, `.input`, `.table`, `.hr`, `.card`, `.text-muted`) plus inline styles for layout.

### 4.1 Tokens

Full sheet in `spec/modernist-tokens.css`. The values the design actually uses:

```
--color-bg          #f3f2f2   page ground
--color-surface     #eae9e9   cards, tree column, run panel, inputs
--color-text        #201e1d   ink
--color-accent      #ec3013   the single accent
--color-divider     color-mix(in srgb, #201e1d 40%, transparent)

neutral ramp   100 #f8f4f4 · 200 #eae7e7 · 300 #d7d3d3 · 400 #bab6b6 · 500 #9b9797
               600 #7d7979 · 700 #605d5d · 800 #444141 · 900 #2d2b2b
accent  ramp   100 #fff2ef · 200 #ffe0d9 · 300 #ffc4b8 · 400 #ff9783 · 500 #ff563c
               600 #dd2b0f · 700 #ae1800 · 800 #7c1405 · 900 #4d170e

--font-heading / --font-body   "Archivo", system-ui, sans-serif   (heading weight 800)
--space-1..8        4 · 8 · 12 · 16 · 24 · 32 px
--radius-sm/md/lg   0px   ← all zero, deliberately
--shadow-sm/md/lg   0 1px 2px / 0 3px 10px / 0 12px 32px  of #2d2b2b at 14/16/22%
```

Type scale: `h1` 42 / `h2` 32 / `h3` 25 / `h4` 20 / `h5` 16 / `h6` 13px. `h6` is uppercase, letter-spacing .08em — it's the card-header style used all over this design. Body 15px / line-height 1.55.

`.text-muted` = `color-mix(in srgb, var(--color-text) 55%, transparent)`. Several places use 45% or 60% inline for a third tier.

### 4.2 Non-negotiable visual rules

- **No rounded corners anywhere.** `--radius-md` is 0 on purpose. If the app's shadcn theme has a non-zero radius, this feature overrides it to 0.
- **Flush left.** Headings, copy, and button labels. A button wider than its label starts text at the left padding edge — the design sets `justify-content:flex-start` on every wide `.btn`.
- **Rules over whitespace.** Major sections divide with 2px `--color-divider`; rows inside a panel divide with 1px. Don't soften to hairlines or replace with gaps.
- **Accent is sparing** — primary button, active tree marker, active tab underline, series highlight, tag emphasis. Everything else is ink on ground.
- **`:focus-visible` is a 2px accent outline at 2px offset.** Never the browser default.

### 4.3 Status colors

Semantic status sits outside the mono palette and is hard-coded in the design. Map these to the app's status tokens if it has equivalents; otherwise use as-is:

| Role | Value | Used for |
|---|---|---|
| success | `#1f9d55` | status dots, checklist ticks, readiness banner left border |
| success (text) | `#2f7a48` | "100% complete", "Stable", best-in-column in the compare table |
| success (bg / border) | `#e8f3ec` / `#bcdcc6` | the "Completed" pill on results |
| warning | `#d99a2b` | run status dot |
| warning (text) | `#c07414` | "2 gaps" flagged |
| info | `#3a7bc0` | queued status dot |
| danger | `#c1503f` | failed status dot |

### 4.4 Dark mode

**The design was never drawn in dark.** The brief asked for light + dark; the prototype only ever rendered light, and the Modernist sheet is a light-ground system.

Because every color in the design is a `var(--*)` or a `color-mix()` over one, dark mode is achievable by re-pointing the tokens — the layout, the `color-mix()` tints and the chart strokes all follow automatically. Suggested inversion, to be reviewed by the requester before shipping:

```
--color-bg: #201e1d;  --color-surface: #2d2b2b;  --color-text: #f3f2f2;
--color-accent: #ec3013;   /* unchanged — it clears 3:1 on both grounds */
--color-divider: color-mix(in srgb, #f3f2f2 34%, transparent);
/* reverse the neutral ramp: 100↔900, 200↔800, 300↔700, 400↔600, 500 stays */
```

Two things need attention on a dark ground:
- Pressed/hover states should step to `--color-accent-400` rather than `-600` (per the design system guide).
- The hard-coded status colors in §4.3 need dark-ground variants; `#e8f3ec`/`#bcdcc6` in particular will not survive inversion.

Treat dark mode as a **follow-up pass**, and flag it — it is the one part of the original brief the design never resolved.

### 4.5 Page frame

Root container: `min-height:100vh`, `background: var(--color-bg)`, **`min-width:1160px`**. The design is desktop-only and does not reflow; below ~1160px it scrolls horizontally. Per-view padding and max-widths differ and are given in each section.

---

## 5. Information architecture & state

```
Experiments list  ──New experiment──▶  Setup  ──Run & view results──▶  Results
      │  ▲                                        ▲   │                  │
      │  └────────── ← Experiments ────────────────┘   │  Back to config  │
      │                                                └──────────────────┘
      └──select 2+ → Compare selected──▶  Compare runs  ──← Experiments──┐
                                                                          ▼
```

- **List** is the landing view.
- **Setup** is reached only via "New experiment"; breadcrumb back to Experiments.
- **Results** is reached by running an experiment *or* by clicking a run in the list. Two exits: "← Experiments" and "Back to configuration".
- **Compare** is reached from the list when 2+ runs are checked. One exit: "← Experiments".

### 5.1 State shape

Transcribed from the prototype, minus the `view` key if you use routes:

```ts
{
  site: SiteId,              // 'befo' default
  selId: string,             // selected tree node id: 'env' | 'agg' | 'b{i}' | 'b{i}a{j}'
  dataTab: 'historical' | 'api' | 'file' | 'forecast',
  optObj: Objective,         // 'selfutil' default
  fcReview: boolean,         // is the inline forecast review revealed
  fcModel: string,           // 'TiDE'
  uncert: boolean,           // true = P10–P90, false = point forecast
  solver: string,            // 'MILP'
  advOpen: boolean,          // optimisation Advanced disclosure
  resTab: 'overview' | 'xai',
  running: boolean,
  progress: number,          // 0–100
  phase: string,
  toast: boolean,
  compareSel: string[],      // ['EXP-2481','EXP-2470','EXP-2477']
  edits: Record<string, string>,   // see 5.3
}
```

### 5.2 Reset rules

These matter — getting them wrong makes the config panel show stale data:

- **Changing `site`** → `selId = 'env'`, `fcReview = false`. (`dataTab` is *not* reset in the prototype.)
- **Selecting a tree node** → `fcReview = false`, `dataTab = 'historical'`.
- **Unmount** → clear the run timer.

### 5.3 The `edits` store

Every prefilled input is **controlled** — `value` + `onChange` — backed by a flat `edits` map, falling back to the fixture default when the key is absent:

```ts
const ev  = (key, fallback) => edits[key] !== undefined ? edits[key] : fallback;
const evh = (key) => (e) => setEdits(prev => ({ ...prev, [key]: e.target.value }));
```

Key format, so edits persist per node and field:

| Field | Key |
|---|---|
| Building type / location / postal / area | `b:{selId}:type` · `:loc` · `:post` · `:area` |
| Asset constraint row *i* | `c:{selId}:{i}` |
| API endpoint (demand or asset) | `api:{selId}` |
| MIP gap | `mipgap` |

This replaced an earlier `defaultValue` approach that rendered blank — see §13.

### 5.4 Run simulation

`RUN_PHASES` and `RUN_TIMING` in `spec/fixtures.ts`. On "Run & view results":

1. `running = true`, `progress = 0`, `phase = 'Loading data from IoE gateway'`.
2. After **300 ms**, tick. Each tick sets `progress`/`phase` from the next entry and schedules the following tick **520 ms** later.
3. After the last phase (100%), wait **620 ms**, then: `running = false`, navigate to Results with `resTab = 'overview'`, and `toast = true`.

Total ≈ 3.0 s. The Run button is *replaced* by the progress card while running — it is not disabled-in-place.

### 5.5 What survives navigation

Setup config (`site`, `selId`, `edits`, objective, solver, model…) must survive Setup → Results → "Back to configuration" — the results page reads `fcModel`, `solver`, `mipGap`, objective and the site's structure to render its metadata, log, KPIs and summary. `compareSel` is shared between the list checkboxes and the compare view (they're the same selection).

If you route these as separate pages, hoist this into a context/provider or a store scoped to the experiments feature. Persisting to URL params is fine and probably nicer, but not required.

---

## 6. Screen A — Experiments list

Container: `padding: 22px 40px 40px`, `max-width: 1120px`.

### Header row
`display:flex; align-items:flex-end; justify-content:space-between; gap:20px; margin-bottom:20px`

- Left: `h1` **"Experiments"** at `font-size:32px; margin:0`. Below it, `p.text-muted` at 15px, `margin:4px 0 0`: *"Finished runs across your demonstration environments. Select two or more to compare."*
- Right: primary button **"New experiment"** with a leading 16px plus icon, `justify-content:flex-start; flex:none`.

### Selection bar
Sits directly on top of the list and shares its border — `border:1px solid divider; border-bottom:0; background: var(--color-surface); padding:10px 14px`, flex, space-between.

- Left: `{n} selected`, 13px, muted.
- Right: only when **2 or more** selected — secondary button **"Compare selected →"**, `padding:5px 14px`.

### The list
Outer `border:1px solid divider`. Each row: `display:flex; align-items:center; gap:14px; padding:12px 14px; border-top:1px solid divider`. Left to right:

| Element | Spec |
|---|---|
| Checkbox | 18px square, `border:1.5px solid`; unchecked = divider border, transparent fill; checked = accent border **and** accent fill with a 12px `--color-bg` check glyph, stroke-width 3 |
| Status dot | 9px **square** (not a circle), color from `STATUS_COLORS` |
| Name (button, `flex:1`, left-aligned) | run name at `font-weight:600`, then ` · {id}` at 12px muted. Clicking opens the run's results. |
| Service tag | `.tag .tag-neutral`, `flex:none` |
| Headline KPI | `width:130px`, right-aligned, 13px, weight 600 |
| Relative time | `width:90px`, right-aligned, 12px, muted |

Five rows from `RUNS`, in fixture order. The checkbox and the name are **separate** click targets — checking a row must not navigate.

**Note:** in the prototype every row opens the same run (`EXP-2481`). With real routes, open `/experiments/{run.id}`; the results content is currently one fixture regardless.

---

## 7. Screen B — Setup (the main screen)

Container: `padding: 22px 40px 36px`, `max-width: 1440px`.

### 7.1 Breadcrumb
12px, color `color-mix(in srgb, var(--color-text) 55%, transparent)`, `margin-bottom:8px`:
`Experiments` (accent, no underline, → list) ` / ` `New experiment` (ink).

### 7.2 Header row
`flex; align-items:center; justify-content:space-between; gap:20px; margin-bottom:16px`

- `h1` **"New experiment"**, 30px.
- Right: a 12px/600 uppercase muted label **"Environment"** (letter-spacing .04em) beside a `select.input` — `width:280px; min-height:42px; font-size:15px; font-weight:600`. Options and labels from `SITE_OPTIONS`; `cursor:pointer`.

### 7.3 Readiness banner
Dismissible, shown by default. `border:1px solid divider`, **`border-left:2px solid #1f9d55`**, `background: var(--color-surface)`, `padding:11px 16px`, `margin-bottom:14px`, `flex; align-items:center; gap:18px; flex-wrap:wrap`.

- `flex:none` label **"Ready to run"** at 14px/600 with a leading 15px check icon stroked `#1f9d55` at stroke-width 2.4.
- `flex:1` checklist: items from `checklistFor(site.agg)`, each a 13px muted inline-flex with a 13px `#1f9d55` check (stroke-width 2.6), wrapping with `gap:6px 16px`.
- `flex:none` ghost button **"Dismiss"**, `padding:2px 8px`.

Once dismissed it stays dismissed for the session. If you wire real validation later, a failing item should render in warning/danger and the Run button should block — the `ok` flag is already in the fixture for this.

### 7.4 The three-column grid

```
display:grid;
grid-template-columns: 250px 1fr 360px;
border: 1px solid var(--color-divider);
align-items: stretch;
```

One outer border; the columns divide with their own `border-right` / `border-left`. No gap.

---

### 7.5 Column 1 — Structure tree (250px)

`border-right:1px solid divider; background: var(--color-surface); padding:14px 0`.

Header: `h6` **"Structure"**, `margin:0 0 8px; padding:0 16px`, color `color-mix(in srgb, var(--color-text) 55%, transparent)`.

**Node construction** (order matters — this is a flat list, not a nested one):

```
push('env', site.name, level 0, kind 'ENV')
if (site.agg) push('agg', 'Centrica', level 1, kind 'AGG');  baseLevel = 2
else                                                          baseLevel = 1
for each building bi:
  push('b{bi}', building.name, level baseLevel, kind 'BLDG')
  for each asset ai:
    push('b{bi}a{ai}', asset.name, level baseLevel+1,
         kind = asset.ck === 'pv' ? 'GEN' : 'CTRL')
```

**Row** — a full-width `button`, `display:flex; align-items:center; gap:9px; padding:8px 14px; position:relative; background:transparent; border:0; text-align:left; font:inherit`.

Children, in order:
1. **Active overlay** (only when selected): absolutely positioned `inset:0`, `background: color-mix(in srgb, var(--color-accent) 8%, transparent)`, `border-left:2px solid var(--color-accent)`, `pointer-events:none`. All following children need `position:relative` to sit above it.
2. **Indent spacer**: `flex:none`, `width: {level * 16}px`.
3. **Icon**: 15px, stroke `currentColor` at stroke-width 1.6, colored by kind — env/agg `var(--color-accent)`, building `var(--color-neutral-600)`, asset `var(--color-neutral-500)`. See §11.
4. **Label**: `flex:1`, 13px.
5. **Kind chip**: `flex:none`, 10px, uppercase, letter-spacing .05em, `color-mix(in srgb, var(--color-text) 45%, transparent)`.

Hover: `background: color-mix(in srgb, var(--color-text) 5%, transparent)`.

Icons are drawn from raw paths in the prototype; use the app's Lucide components instead (§11).

---

### 7.6 Column 2 — Config panel (`1fr`)

`padding:22px 26px; min-height:580px`.

Every node type shares the same two-line header:
- Kicker: 11px, uppercase, letter-spacing .08em, weight 600, muted — the node kind (`Environment` / `Aggregator` / `Building` / `Asset`).
- `h3` at **22px**, `margin-bottom:18px` — the node label.

Then one of five bodies, selected by node type. Note the asset branch splits on `isMetered()`.

#### The definition row

Used throughout the environment and aggregator panels:

```
display:grid; grid-template-columns:170px 1fr; gap:16px;
padding:12px 0; border-top:1px solid var(--color-divider);
```
Label: 14px muted. Value: `font-weight:600`. The **last** row in a group also carries `border-bottom:1px solid divider`. Rows containing a control add `align-items:center` (or `align-items:start` for wrapping tag groups).

#### 7.6.1 Environment

| Row | Value |
|---|---|
| Region | `{country} · {app}` |
| Tariff | `{tariff}` |
| Carbon factor | `0.32 kgCO₂/kWh` (static) |
| Weather source | `.seg`: **KNMI** (default) · ECMWF · None |
| Privacy & compute | `.seg`: **On-site gateway** (default) · Cloud |

Then a 13px muted paragraph, `margin-top:12px`:
`"{structureSummary(site)}. Objective & solver are set in the run panel; markets under the aggregator."`

#### 7.6.2 Aggregator (only exists when `site.agg`)

Lead paragraph, 13px muted, `margin:0 0 10px`: *"Fixed by this use case — Centrica pools the environment's flexibility and routes it to markets."*

| Row | Value |
|---|---|
| Provider | `Centrica` |
| Market products | tag row, `gap:8px`, wrapping: `.tag-accent` **"Day-ahead ✓"**, `.tag-accent` **"Congestion / CSP ✓"**, `.tag-outline` **"+ Imbalance"**, `.tag-outline` **"+ aFRR"** (the outline ones are `cursor:pointer` affordances — inert in the prototype) |
| Allocation | `.seg`: **Value-stacking** (default) · Single product |

#### 7.6.3 Building

Outer: `flex; flex-direction:column; gap:20px`.

**Top block** — `flex; gap:18px`:
- **Fixed illustration**: `130×96`, `flex:none`, `border:1px solid divider`, `background: var(--color-bg)`, centred 52px building glyph stroked `var(--color-neutral-500)` at stroke-width 1.4. **No upload** — this was explicitly de-scoped.
- **Editable fields**: `flex:1; display:grid; grid-template-columns:110px 1fr; gap:10px 14px; align-content:start; align-items:center`. Labels 13px muted; inputs `.input`, controlled (§5.3).

| Label | Key | Extra |
|---|---|---|
| Type | `b:{selId}:type` | |
| Location | `b:{selId}:loc` | |
| Postal code | `b:{selId}:post` | `max-width:140px` |
| Floor area | `b:{selId}:area` | `max-width:140px` |

**Demand card** — `border:1px solid divider; padding:14px 16px`:
- Title **"Demand"**, weight 600, `margin-bottom:4px`.
- Sub: 13px muted, `margin-bottom:12px` — *"Carriers to forecast for this building"*.
- Carrier tags: `.tag-accent` per entry of `carriersFor(site)`, each suffixed ` ✓`. `flex-wrap; gap:8px; margin-bottom:14px`.
- **"Data source"** 12px muted label, then the data-source `.seg` (§7.6.5) and its active panel.

#### 7.6.4 Asset — metered (PV only)

`flex-direction:column; gap:20px`.

Definition grid, `grid-template-columns:170px 1fr; gap:8px 16px; font-size:14px` (no row borders here — it's a tight pair list): **Type** / **Capacity** / **Parent building**.

Then the **Data source** card, same frame as Demand:
- Title "Data source"; sub 13px muted *"Metered generation — historical series or forecast"*.
- The data-source `.seg` and panel (§7.6.5).

#### 7.6.5 Data-source tabs

A 4-option `.seg`, `margin-bottom:14px`: **Historical** (default) · **API** · **File** · **Forecast**. One panel shows at a time.

> The `.seg` must not stretch. See §13.

**Historical** — three stat cards, `grid-template-columns:1fr 1fr 1fr; gap:12px`. Each `border:1px solid divider; padding:10px 12px`, with a heading-font value at 18px/700 over a 12px muted caption.

| | Building demand | PV asset |
|---|---|---|
| 1 | `18,624` / rows · hourly | `12,480` / rows · hourly |
| 2 | `2019–2024` / coverage | `99.4%` / complete |
| 3 | `100%` / complete — value in `#2f7a48` | `2 gaps` / flagged — value in `#c07414` |

**API** — `flex; gap:10px; align-items:center`: a `flex:1` controlled `.input` holding the endpoint (`api:{selId}`), plus a secondary button — **"Test"** on demand, **"Crawl"** on an asset.

**File** — a drop target: `border:1.5px dashed divider; padding:18px; text-align:center; font-size:14px`, muted: *"Drop CSV / Parquet here, or `browse`"* (browse is a link). Inert in the prototype.

**Forecast** — the panel that carries the forecast step:

*On building demand* — a read-only 2-column detail grid first (`gap:10px 20px; font-size:13px; margin-bottom:14px`), each cell a space-between row with `border-bottom:1px solid divider; padding-bottom:6px`:

| Model | Horizon | Training window | Last trained |
|---|---|---|---|
| `{fcModel}` | `Day-ahead · 24 h` | `24 months` | `6 days ago` |

Then **"Covariates"** (12px muted) and a `.tag-neutral` chip row from `COVARIATES`.

*On a PV asset* — instead of the detail grid, a `.field` with a 12px label **"Model"** and a 140px `select.input` over `FORECAST_MODELS`.

*Both* then show, in a `flex-wrap; gap:12px; align-items:flex-end; margin-bottom:12px` row:
- **"Uncertainty"** 12px muted label over a `.seg`: **P10–P90** (default) · **Off**.
- A primary button, `justify-content:flex-start`, with a 15px filled play triangle (`M6 4l14 8-14 8V4z`): **"Run forecast"** on demand, **"Forecast {asset.type}"** on an asset.

Clicking it sets `fcReview = true`, revealing the review **inline, below, in this panel** — never in the right rail.

**Inline forecast review** — `border-top:1px solid divider; padding-top:14px`:
- Header row, space-between, baseline-aligned: `h6` **"Forecast review · demand"** / **"· {asset.type}"**; right, 12px muted: `{fcModel} · {P10–P90 | point}`.
- `ForecastReviewChart` (`spec/charts.tsx`) — `demand` variant for building demand, `generation` for PV.
- Stats row, `flex; gap:22px; margin-top:10px`. Each: heading-font value at 20px/800 followed by a 12px muted unit. Last child is a `margin-left:auto` secondary button **"Use this forecast"** (inert).

| | Building demand | PV asset |
|---|---|---|
| stats | `4.2%` MAPE · `12.8` RMSE kWh · `91%` coverage | `3.6%` MAPE · `94%` coverage |

#### 7.6.6 Asset — controllable (BESS / EV / heat pump / CHP / thermal)

`flex-direction:column; gap:18px`.

Definition grid as in 7.6.4, but the second label is **"Rating"** not "Capacity": **Type** / **Rating** / **Parent building**.

**Operating constraints card** — `border:1px solid divider; padding:14px 16px`:
- Title **"Operating constraints"**, weight 600.
- Note, 13px muted, `margin:4px 0 6px`: *"Controllable device — no historical series. The optimiser dispatches it within these limits."*
- One row per constraint from `constraintsFor(asset)`: `flex; align-items:center; gap:16px; padding:9px 0; border-top:1px solid divider`. Label `flex:none; width:200px; font-size:14px`, muted. Value: controlled `.input`, `max-width:200px`, key `c:{selId}:{i}`.

The first constraint row echoes the asset's own rating for **BESS** (energy capacity — the part of `cap` before `" / "`), **heat pump**, **CHP** and **thermal storage** (the full `cap`). **EV chargers are the exception**: their first row is "Max charge power", which is a different quantity from `cap` (e.g. `"6 × 22 kW"`), so it keeps its own default. `constraintsFor()` already encodes this.

**No data-source tabs on this branch.** That's the point of the metered/controllable split.

---

### 7.7 Column 3 — Run panel (360px)

`border-left:1px solid divider; background: var(--color-surface); padding:16px; display:flex; flex-direction:column; gap:16px`.

Order is fixed and was specifically requested: **map → numbers → optimisation → run.**

**1. Locator map card** — `border:1px solid divider; background: var(--color-bg)`. Header `padding:9px 12px; border-bottom:1px solid divider` with `h6` **"Location · {country}"**. Body: the map iframe at `height:160px; border:0; width:100%` (§12).

**2. KPI 2×2** — `border:1px solid divider; background: var(--color-bg); display:grid; grid-template-columns:1fr 1fr`. Cells `padding:11px 13px`; the first two get `border-bottom`, cells 1 and 3 get `border-right` — producing an internal cross with no outer double-border. Value: 22px, weight 800, heading font. Label: 11px muted. Data = `KPIS[objective]`.

**3. Optimisation** — `border-top:1px solid divider; padding-top:12px`:
- `h6` **"Optimisation"**, `margin:0 0 3px`.
- 12px muted paragraph, `margin:0 0 10px`: *"The run's target — forecasts feed in from the assets."*
- **"Objective"** 12px muted label, then a full-width `.seg` laid out as `display:grid; grid-template-columns:1fr 1fr 1fr 1fr; width:100%; margin-bottom:12px`, options centred (`justify-content:center`): **Self-util.** (default) · Cost · Peak · CO₂. Single-select. Changing it rewrites the KPI grid, the results title, the summary sentence and the waterfall label.
- `.field` **"Solver"** with an inline help `?` beside the label, then a `select.input` over `SOLVERS`.
- **"Advanced"** disclosure: a full-width button, space-between, `padding:10px 0 2px`, label 13px/600, trailing 16px chevron-down. When open: `border-top:1px solid divider; padding-top:12px; margin-top:6px; flex column; gap:12px`, containing
  - **"Optimisation horizon"** `.seg`: **Day-ahead** (default) · Intraday · Real-time
  - **"Time resolution"** `.seg`: **Hourly** (default) · 15-min
  - `.field` **"MIP gap"** with a `?` help and a controlled `.input` (key `mipgap`, default `0.5 %`)
- Footer, 12px muted, `margin-top:12px`: `Markets: ` + an ink/600 span — `"Day-ahead + congestion (Centrica)"` when `site.agg`, else `"self-consumption only"`. Read-only; it points back at the aggregator node.

**Inline help `?`** — a 14px circle (`border-radius:50%` — the one intentional exception to the zero-radius rule, because it's a glyph not a surface), `1px solid divider`, 9px/700 text, `cursor:help`, muted at 60%. Native `title` in the prototype; use the app's Tooltip. Copy:
- Solver: *"MILP: exact optimal schedule. RL agent: fast, self-learning. Heuristic: rule-based fallback."*
- MIP gap: *"How close to the proven optimum before stopping. Smaller = more exact, slower."*

**4. Run** — mutually exclusive:
- Idle: primary button **"Run & view results"**, `justify-content:flex-start; min-height:46px; font-size:15px`, leading 17px filled play triangle.
- Running: a card `border:1px solid divider; background: var(--color-bg); padding:14px 16px` — a space-between 13px row (`{phase}…` at weight 600, `{progress}%` muted), then a 6px `--color-neutral-200` track with a 6px accent fill at `width:{progress}%` and `transition: width .45s ease`.

---

## 8. Screen C — Results

Container: `padding: 22px 40px 48px`, `max-width: 1320px`.

### 8.1 Breadcrumbs
`flex; align-items:center; gap:14px; margin-bottom:12px`: ghost button **"← Experiments"** (`padding:0`), a 12px muted `·`, ghost button **"Back to configuration"**.

### 8.2 Header
`flex; align-items:flex-start; justify-content:space-between; gap:20px`.

Left:
- Status row, `gap:12px; margin-bottom:4px`: the **Completed pill** — `font-size:12px; font-weight:700; color:#2f7a48; background:#e8f3ec; border:1px solid #bcdcc6; padding:3px 11px`, with a leading 8px `#1f9d55` square — text **"Completed · 3m 12s"**. Beside it, the run id at 13px muted.
- `h1` at 30px: `"{site.name} — {OBJECTIVE_TITLE[objective]}"`.
- `p.text-muted` at 15px, `margin-top:2px`: `runSummary(...)` — e.g. *"Forecast PV generation & Heat / cooling across 1 building with TiDE, then optimise dispatch (MILP) for self-utilisation, value-stacking day-ahead + congestion via Centrica."*

Right, `flex:none; gap:8px`: secondary **"Export report"**, primary **"Deploy schedule"**. Both inert.

### 8.3 KPI row
`display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin:20px 0`. Cards `border:1px solid divider; background: var(--color-surface); padding:16px 18px`. Value **32px**/800 heading font; label 13px muted. Same `KPIS[objective]` data as the run panel — only the type size differs.

### 8.4 Tabs
`flex; border-bottom:2px solid divider; margin-bottom:18px`. Two tabs only: **Overview** · **Explainability**. Buttons: `padding:10px 18px; font-size:14px; font-weight:600`, ink. Active: an absolutely-positioned 2px accent bar at `left:0; right:0; bottom:-2px`, overlapping the container's own rule. Hover: `color: var(--color-accent)`.

### 8.5 Overview tab

`flex; flex-direction:column; gap:20px`.

**Row 1** — `grid-template-columns:1fr 360px; gap:20px; align-items:start`:

- **Load — actual vs. forecast vs. optimised.** Card with a `padding:12px 16px; border-bottom` header (`h6`) and a `padding:16px` body: `LoadComparisonChart`, then a legend row (`flex; gap:18px; margin-top:8px; font-size:12px`, muted) with 16×2px rule swatches per `LOAD_LEGEND`.
- Right column, `flex column; gap:14px`:
  - **Revenue by product.** Header `padding:11px 14px`; body `padding:14px; flex column; gap:10px`. Per entry of `revenueFor(site.agg)`: a 13px space-between row (name / value at 600) over a 6px `neutral-200` track with a 6px accent fill at `width:{w}`.
  - **Location · {site.name}.** Same card header, then the map iframe at `height:140px`.

**Row 2 — Energy flow · grid ↔ assets ↔ loads.** Full-width card, `padding:16px` body, `EnergyFlowSankey`.

**Row 3 — Demand intensity · week × hour.** Card, body `padding:14px 16px`. A `grid-template-columns:repeat(24,1fr); gap:2px` of 168 cells at `height:13px` from `demandHeatmap()`. Below, an 11px muted space-between caption row (`margin-top:6px`): `00:00` · `7 days × 24 h` · `24:00`.

**Row 4 — Operations.** This is the merged section (formerly three separate tabs). `flex column; gap:20px; margin-top:8px`, opening with a `.hr` (2px, `margin:0`) then `h4` **"Operations"**.

1. **Control schedule · next 24 h** — card, `padding:16px 18px`.
   - Header: space-between, baseline — `h6` title, right 12px muted *"hourly dispatch set-points"*.
   - **"Battery state of charge"** 12px muted label (`margin:12px 0 6px` on the wrapper), then `BatterySocSparkline`.
   - Gantt rows, `flex column; gap:8px; margin-top:8px`. Take the first **4** names from `dispatchableFor(site)`; assign `SCHEDULE_PATTERNS[i % 3]`. Each row: `flex; align-items:center; gap:12px` — a `width:130px; flex:none` 13px/600 name, then a `flex:1; height:24px; position:relative; background: var(--color-neutral-200)` track holding absolutely-positioned blocks.
   - Legend, `flex; gap:18px; margin-top:14px; font-size:12px`, muted, with 14×10px swatches: `neutral-400` **Charge / absorb** · accent **Discharge / deliver** · `neutral-200` **Idle**; then `00:00 → 24:00` pushed right with `margin-left:auto`.
2. **Two cards side by side** — `grid-template-columns:1fr 1fr; gap:20px; align-items:start`, both `padding:16px 18px`:
   - **Run & system** — `h6` + rows from `runMetaFor(...)`: `flex; justify-content:space-between; gap:16px; padding:9px 0; border-top:1px solid divider; font-size:14px`. Key muted, value 600 right-aligned.
   - **Data sources** — `h6` + a `.table` with headers `Series · Source · Rows` over `DATA_ROWS`.
3. **Run log** — card, `padding:16px 18px`, `h6` **"Run log"**. Rows from `logStepsFor(...)`: `flex; align-items:center; gap:14px; padding:10px 0; border-top:1px solid divider` — an 8px `#1f9d55` square, a `width:90px` 13px muted **monospace** timestamp (`ui-monospace, Menlo, monospace`), then the 14px message.

### 8.6 Explainability tab

`flex column; gap:20px`. Six blocks, in this order:

1. **Row** `1fr 360px`, `gap:20px; align-items:start`:
   - **Forecast drivers · SHAP importance** — card `padding:16px 18px`. `h6` + 13px muted sub *"Which inputs moved the demand forecast most, globally across the horizon."* Then bar rows (`flex column; gap:11px`) from `XAI_IMPORTANCE`: `width:150px` muted 13px label, `flex:1; height:16px` `neutral-200` track with accent fill at `{w}`, `width:42px` right-aligned 13px/600 value.
   - **Model confidence** — card. `h6` + rows from `MODEL_CONFIDENCE`: 13px space-between with `border-top:1px solid divider; padding-top:8px`, `gap:8px`. Key muted, value 600; the "Stable" row's value is `#2f7a48`.
2. **Feature contribution · by hour** — full-width card. `h6` + sub *"How strongly each driver pushed the forecast up (accent) across the day."* Then, per row of `xaiHeatmap()`: `flex; align-items:center; gap:10px` — a `width:130px` 12px muted feature label, then a `flex:1; grid-template-columns:repeat(12,1fr); gap:2px` strip of 16px cells. Footer: 11px muted space-between `00:00 / 12:00 / 24:00` with `padding-left:140px` to clear the labels.
3. **Row** `1fr 1fr`:
   - **High-error periods** — `.table`, headers `When · MAPE · Likely cause`, from `HIGH_ERROR_PERIODS`. The MAPE cell is 700 and **accent**; the cause cell is muted.
   - **Seasonal accuracy · MAPE** — bar rows from `SEASONAL_ACCURACY`: `width:70px` label, 16px track, `width:44px` value.
4. **Why this prediction · 18:00 peak** — full-width card. `h6` + sub *"Local SHAP breakdown — how each driver moved a single forecast point from the model's base value."* Rows from `LOCAL_WATERFALL`, `gap:9px`: `width:160px` muted 13px label, `flex:1; height:18px` `neutral-200` track with a fill of `width:{w}` and `background:{c}`, then a `width:64px` right-aligned 13px/700 value in `{tc}`.
5. **Row** `1fr 1fr`:
   - **Partial dependence · temperature** — `h6` + sub *"Predicted demand as temperature varies, all else held."* + `PartialDependenceChart` + an 11px muted space-between tick row (`margin-top:4px; padding-left:30px`) from `PARTIAL_DEPENDENCE_TICKS`.
   - **Actual vs. predicted** — `h6` + sub *"Points on the diagonal = perfect calibration."* + `CalibrationScatter`.
6. **Insights** — card, `h6` + rows from `INSIGHTS`: `flex; gap:10px; align-items:flex-start; font-size:14px; line-height:1.5`, each with a 15px accent-stroked lightbulb icon (`flex:none; margin-top:3px`).

> The local-waterfall rows in this tab use a **plain** track (fill starts at 0). The compare-view waterfall (§9) uses an **offset** track. Don't unify them into one component without keeping both behaviours.

### 8.7 Completion toast

`position:fixed; right:20px; bottom:20px; z-index:60`, `background: var(--color-text); color: var(--color-bg)`, `padding:12px 16px`, `flex; align-items:center; gap:12px`, `box-shadow: var(--shadow-lg)`. A 16px check icon, then 14px/600 text **"Run complete — EXP-2481 · 3m 12s"**, then a bare `×` dismiss button (18px, `line-height:1`).

Fired by the run simulation completing (§5.4). No auto-dismiss in the prototype — if the app's toast primitive auto-dismisses, that's an acceptable improvement.

---

## 9. Screen D — Compare runs

Container: `padding: 22px 40px 40px`, `max-width: 1100px`.

Header: ghost **"← Experiments"** (`padding:0; margin-bottom:12px`); `h1` **"Compare runs"** at 30px (`margin:0 0 4px`); 15px muted paragraph *"Toggle runs to add or remove them from the comparison."* (`margin:0 0 18px`).

Body: `flex column; gap:20px`.

**1. Runs to compare** — card `padding:14px 16px`. A 14px/600 label **"Runs to compare"** (`margin-bottom:10px`), then a wrapping chip row (`gap:8px`) over all of `RUNS`. Each chip is a button, `padding:5px 12px; font-size:13px; inline-flex; align-items:center; gap:7px`, with a leading 9px square:

| | Selected | Unselected |
|---|---|---|
| border | the run's series color | `var(--color-divider)` |
| background | `color-mix(in srgb, {color} 12%, transparent)` | `transparent` |
| square | the run's series color | `var(--color-neutral-300)` |
| text | `var(--color-text)` | `var(--color-text)` |

**Series colors** come from `COMPARE_PALETTE` indexed by the run's position **within the current selection** (`selected.findIndex(...) % 5`) — so colors reshuffle as runs are added and removed. That's the prototype's behaviour; it keeps the accent on the first-selected run.

**Toggle guard:** you cannot deselect the last remaining run. `if (selected.length <= 1 && isSelected) return;`

**2. Comparison table** — card wrapper with `overflow-x:auto`, containing a `.table`. First column header **"Metric"**; one further header per selected run, colored with its series color. One row per `COMPARE_METRICS` entry. Per cell: the raw value string; the **best** value in the row is `font-weight:700` and `color:#2f7a48`, others 600 and ink. Best = min for `cost`/`peak`/`co2`, max for `ss`, compared via `cleanMetric()`.

**3. Load profile · selected runs** — card with `h6` header and `padding:16px` body: `CompareOverlayChart` fed one line per selected run, then a wrapping legend (`gap:16px; margin-top:8px; font-size:12px`, muted) with 16×2px rule swatches.

**4. Where the savings come from · this run** — card `padding:16px 18px`. `h6` + 13px muted sub *"Daily energy cost, no-action baseline → optimised."* Rows from `waterfallFor(site.agg)`, `gap:10px`: `width:150px` muted 13px label; a `flex:1; height:20px; position:relative` `neutral-200` track holding an **absolutely-positioned** span at `left:{l}; width:{w}; background:{c}` (`top:0; bottom:0`); then a `width:64px` right-aligned 13px/700 value in `{tc}`.

---

## 10. Shared components

Worth extracting; each appears 3+ times.

| Component | Where | Notes |
|---|---|---|
| `Panel` | everywhere | `border:1px solid divider` + optional `h6` header bar (`padding:11–12px 14–16px; border-bottom:1px solid divider`) + body. Background is `--color-surface` on results/compare, `--color-bg` inside the run panel. |
| `KpiTile` | run panel (22px), results (32px) | value + label, size as a prop |
| `BarRow` | revenue, SHAP, seasonal | label width, track height, value width all vary — take them as props |
| `WaterfallRow` | XAI local, compare savings | needs an `offset` mode |
| `DefinitionRow` | env, aggregator, run meta | `170px 1fr` grid vs `space-between` flex — two variants |
| `Heatmap` | demand intensity (24 cols, 13px), XAI contribution (12 cols, 16px) | columns + cell height as props |
| `SegControl` | ~10 uses | maps to shadcn `ToggleGroup`; see §13 for the stretch bug |
| `DataSourceTabs` | demand, PV asset | 4-way seg + panel switch; the Forecast panel differs per host |
| `LocatorMap` | run panel (160px), results (140px) | iframe wrapper, height as a prop |
| `InlineHelp` | solver, MIP gap | the 14px `?` circle |
| `StatCard` | historical panels | 18px heading-font value + 12px caption, optional value color |

### shadcn mapping

If the codebase has shadcn primitives, prefer them for behaviour and accessibility, then restyle to the tokens (zero radius, flush-left labels):

| Design element | shadcn |
|---|---|
| Panels / KPI tiles | `Card` (drop its default padding and radius) |
| Tags / chips | `Badge` (variants: accent, neutral, outline) |
| Buttons | `Button` (primary / secondary → `outline` / ghost) |
| Environment picker, model, solver | `Select` |
| Segmented controls | `ToggleGroup` `type="single"` |
| Advanced disclosure | `Accordion` or `Collapsible` |
| Results tabs | `Tabs` |
| Data-source tabs | `ToggleGroup` (visually a seg, not a tab bar) |
| Tables | `Table` |
| `?` help | `Tooltip` |
| Run progress | `Progress` |
| Completion toast | `Toast` / `Sonner` |
| Row checkboxes | `Checkbox`, restyled square with an accent fill |

There are **no sliders** in the final design — an earlier iteration had them; they were replaced by text inputs and segmented controls.

---

## 11. Icons

Lucide only, per the design system. The prototype hand-draws tree glyphs from raw paths at 15px, stroke-width 1.6, `stroke:currentColor`, round caps/joins. Replace with Lucide components:

| Kind | Lucide | Prototype paths (fallback / verification) |
|---|---|---|
| `env` | `Globe` | circle + `M3 12h18` + two meridian curves |
| `agg` | `Layers` | `M12 2l9 5-9 5-9-5 9-5z` + two lower plates |
| `building` | `Building2` (or `House`) | `M3 21h18` · `M5 21V7l7-4 7 4v14` · `M9 21v-5h6v5` |
| `pv` | `Sun` | 8 rays + centre circle |
| `bess` | `BatteryMedium` | `M4 8h13v8H4z` + terminal + two bars |
| `ev` | `Plug` | two prongs + body + cord |
| `hp` | `Flame` | `M12 3c3 4 4.5 6 4.5 9a4.5 4.5 0 01-9 0c0-1.6.8-2.8 1.8-3.9` |
| `chp` | `Zap` | `M13 2L4 14h7l-1 8 9-12h-7z` |
| `thermal` | **reuse `hp`** | the prototype maps `thermal → hp` explicitly |

Other icons in the design: `Plus` (16px, New experiment), `Check` (12/13/15/16px — checkboxes, checklist, banner, toast), `ChevronDown` (16px, Advanced), `Lightbulb` (15px, Insights), a filled play triangle `M6 4l14 8-14 8V4z` (15px on forecast buttons, 17px on Run — this one is `fill:currentColor`, not stroked), and the 52px building illustration in the Building panel.

---

## 12. The locator map

`spec/site-map.html` is a **standalone** page embedded via `<iframe>`. Ship it as a static asset (e.g. `public/experiments/site-map.html`) and point the iframe at `.../site-map.html?site={siteId}`.

- d3 v7 + topojson-client v3 from unpkg (with SRI hashes — keep them), Natural Earth `world-atlas@2.0.2/countries-110m.json` from jsDelivr.
- Mercator projection fit to a `MultiPoint` of `[[1,49],[15,61]]` — a fixed NL/BE/SE window, not fit to the data.
- Countries: `fill #eae9e9`, `stroke #c9c6c6` at 0.6.
- Pins: selected `r=6`, `fill #ec3013`, 2px `#f3f2f2` halo, plus a 12px/700 Archivo label offset `(+10, +4)`. Others `r=3.5`, `fill #9b9797`, 1px halo.
- Body background `#f3f2f2`, Archivo.
- Coordinates are duplicated in `SITE_COORDS` — keep the two in sync.

**Two things to check on the target machine:**
1. **CSP / offline.** Three third-party CDN requests. If the app has a strict CSP or must work offline, vendor d3, topojson and the topojson file locally and adjust the paths. The SRI hashes only cover the two unpkg scripts.
2. **Dark mode.** The map's colors are hard-coded, not tokenised. If dark mode ships, the map needs its own palette (pass a `theme` query param, or read `prefers-color-scheme` inside the iframe).

A React + d3 component rendering inline would avoid the iframe entirely and is a reasonable substitution — the visual spec above is what must match. The iframe exists only because the design tool needed it.

---

## 13. Bugs already fixed — do not reintroduce

These were found and fixed during design review. They're easy to recreate.

**1. Segmented controls stretching.** A `.seg` placed in a grid cell stretches to the cell width, so the last option absorbs the leftover space — the user reported this as *"why is the None button a bit longer?"*. Fixed with a global `.seg { justify-self: start; }`.

Apply the same: segs are **intrinsically sized** and left-aligned, **except** the Objective seg in the run panel, which is deliberately full-width (`width:100%; display:grid; grid-template-columns:1fr 1fr 1fr 1fr`) with centred options. Note the objective seg is the *only* one whose labels are centred; everywhere else `.seg-opt` labels sit flush left per the design system.

**2. Blank prefilled inputs.** Using `defaultValue` on the inputs rendered them empty, because the value wasn't available at mount. Every prefilled input is **controlled** — `value` + `onChange` against the `edits` store (§5.3). Keep that.

**3. Carrier matching was case-sensitive.** Befo's "Process heat" asset failed to surface the "Heat / cooling" carrier. `carriersFor()` tests the asset *kind* (`/hp|thermal|chp/` against `ck`), not a display string — don't "improve" it into a name match.

**4. Slider thumbs rendered browser-blue.** The design system themes interactive states; native controls don't inherit. There are no sliders in the final design, but the lesson applies to any native input you add: theme the thumb/track explicitly.

---

## 14. Accessibility

The prototype is a design mock and is thin here. Bring it up to the app's standard:

- **Tree**: it's a flat list of buttons with visual indentation. Give it `role="tree"` / `role="treeitem"` with `aria-level` (the level is already computed) and `aria-selected`, or — simpler and honest — a `<nav>` with a labelled list and `aria-current="true"` on the active row. Arrow-key navigation is a genuine improvement; the user asked for better keyboard nav and it was left as a remaining item.
- **Segmented controls** are `.seg-opt` labels wrapping visually-hidden radios — that's already accessible. Preserve the radio semantics (shared `name` per group) if you hand-roll; shadcn `ToggleGroup` handles it.
- **Selection checkboxes** in the list must be real checkboxes with accessible names ("Select {run name} for comparison"), not the prototype's styled buttons.
- **Charts** are decorative SVG in the prototype. Add `role="img"` + `aria-label` (already in `spec/charts.tsx`), and expose the underlying numbers in text — the bar rows and tables already do this; the line charts don't. A `<figcaption>` or an adjacent data table would close the gap.
- **Heatmaps** are 168 and 60 unlabelled cells. Give each a `title`/`aria-label` with its day/hour and value, or mark the grid `aria-hidden` and provide a summary.
- **Colour is load-bearing** in two places: status dots and best-in-column highlighting in the compare table. Both need a non-colour cue — a text status label, and a "best" marker or `aria-label` suffix.
- **Focus**: `:focus-visible { outline: 2px solid var(--color-accent); outline-offset: 2px }` is in the token sheet. Check it survives on the tree rows and chips, which have custom backgrounds.
- **Contrast**: the accent-on-ground pair is tuned to ~3:1 — fine for icons, large text and chrome, **not** for body copy. For paragraph-size accent text use `--color-accent-700`. Watch `.text-muted` at 55% and the 45%/60% inline variants against the 15px body size.
- **Motion**: the progress bar animates width and the run simulation is timed. Respect `prefers-reduced-motion` — drop the transition, keep the state changes.

---

## 15. Build order

Each step is independently reviewable.

1. **Foundation.** Copy `spec/fixtures.ts`. Decide the token strategy (§3/§4) and get Archivo, zero radius, and the `--color-*` variables resolving inside the feature. Verify a `.btn`-equivalent and a `.seg`-equivalent look right against the design system's `components/buttons.html` and `forms.html`.
2. **Screen A (list).** Small, self-contained, exercises tags, status colors, checkbox selection and the shared selection state.
3. **Setup skeleton.** The 3-column grid, the environment dropdown, the readiness banner, and the tree (all six sites — check Bengtsfors drops the AGG node and Three Households renders three buildings with their own assets).
4. **Config panels.** Environment → Aggregator → Building → metered asset → controllable asset. Do the `edits` store first; everything else depends on it.
5. **Data-source tabs + inline forecast review.** Including both chart variants and both stat sets.
6. **Run panel.** Map, KPI grid, objective seg, solver, Advanced, then the run simulation and progress state.
7. **Screen C (results).** Header + KPI row + tabs, then Overview (charts, Sankey, heatmap), then the merged Operations section, then Explainability. Verify the objective→KPI→title→summary chain.
8. **Screen D (compare).** Chip toggling, dynamic table with best-per-metric, overlay chart, waterfall.
9. **Toast, breadcrumbs, all navigation paths.**
10. **Accessibility pass** (§14), then **dark mode** (§4.4) if confirmed.

---

## 16. Acceptance checklist

Structure & data
- [ ] Six environments in the dropdown, labelled per `SITE_OPTIONS`; `befo` is the default
- [ ] Tree is `Environment → Centrica → Buildings → Assets`; Bengtsfors has **no** Centrica node and its building sits at level 1
- [ ] Three Households renders 3 buildings, each with its own assets
- [ ] Asset kind chips read `GEN` for PV and `CTRL` for everything else
- [ ] Changing environment resets selection to the env node and hides any forecast review
- [ ] Selecting a node resets the data tab to Historical and hides the forecast review

Config panels
- [ ] PV assets show data-source tabs; BESS/EV/HP/CHP/thermal show operating constraints and **no** tabs
- [ ] Constraint rows match the kind; the asset's rating is substituted into the first row for BESS (part before " / "), heat pump, CHP and thermal — but **not** for EV chargers
- [ ] Building type / location / postal / floor area are editable and edits persist when you navigate away and back
- [ ] Befo's "Process heat" surfaces the "Heat / cooling" carrier
- [ ] All four data-source panels render; API endpoint is editable; File is a dashed drop target
- [ ] "Run forecast" reveals the review **inline below the button**, not in the right rail
- [ ] Demand review shows MAPE/RMSE/coverage; PV review shows MAPE/coverage only

Run panel
- [ ] Order is map → numbers → optimisation → run
- [ ] Objective is single-select and rewrites the KPI grid immediately
- [ ] Advanced collapses/expands; MIP gap is editable
- [ ] Markets line reads "Day-ahead + congestion (Centrica)", or "self-consumption only" for Bengtsfors
- [ ] Run replaces the button with the progress card, steps through 5 phases in ~3 s, lands on Results, fires the toast

Results
- [ ] Title is `{environment} — {objective}`; the summary sentence matches `runSummary()`
- [ ] Two tabs only: Overview, Explainability
- [ ] Operations (control schedule, run & system, data sources, run log) is **inside** Overview, under a 2px rule and an "Operations" heading
- [ ] Control schedule lists up to 4 dispatchable assets from the selected environment
- [ ] Explainability has all six blocks in order (§8.6)
- [ ] Revenue-by-product falls back to the 2-bar self-consumption set for Bengtsfors
- [ ] Both exits work: "← Experiments" and "Back to configuration"

Compare
- [ ] Reached from the list, **not** from a run's results
- [ ] 3 runs preselected; chips toggle; the last remaining run cannot be deselected
- [ ] Table columns and the overlay chart both recompute on toggle; series colors follow selection order
- [ ] Best value per metric is bolded green (min for cost/peak/CO₂, max for self-sufficiency)

Visual
- [ ] Zero border radius anywhere except the `?` help circle and the radio dots
- [ ] Archivo throughout; headings at weight 800
- [ ] Button labels flush left on any button wider than its label
- [ ] Section rules 2px, row rules 1px
- [ ] No `.seg` stretches to fill its container except the Objective seg
- [ ] Focus rings are 2px accent, never browser blue
- [ ] Renders correctly at 1440px; scrolls rather than reflows below 1160px

---

## 17. Open questions

Worth confirming before or during the build. None of them block starting.

1. **Dark mode.** Never designed. §4.4 proposes a derivation; the status colors and the locator map need real decisions. Is dark in scope for this pass?
2. **Results are one fixture.** Every run in the list opens the same result content (`EXP-2481`). Should list rows carry per-run results, or is a single representative run fine for now?
3. **"New experiment" doesn't save.** There's no persistence step — a configured run produces results directly. Is there meant to be a "Save draft" (it existed in an early wireframe, then disappeared)?
4. **Inert affordances.** These render but do nothing in the prototype: "Use this forecast", "Test"/"Crawl", the File drop target, "+ Imbalance"/"+ aFRR" market chips, "Export report", "Deploy schedule". Which need real behaviour in v1?
5. **Aggregator is always Centrica.** Hard-coded. Will there be more providers?
6. **Carbon factor `0.32 kgCO₂/kWh`** is static across all six sites — should it be per-environment?
7. **Locator map delivery** — iframe + CDN d3, or an inline React/d3 component? (§12)
8. **Keyboard navigation of the tree** was on the user's improvement list and never built. In scope?
