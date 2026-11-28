# Design Reference Analysis — Soft/Editorial Direction for DigiRES

> Source references analyzed: **Dropify** logistics dashboard (#10), **Atlas-style** journey-analytics canvas (#11), **Mobbin** browse directory (#12).
> Goal: define a cohesive visual + interaction language for the DigiRES dashboard and the energy-system editor, in the *soft-borderless + editorial-typographic* school, with **calm/Linear-style** motion.
> This doc is analysis + tokens + component specs. It complements `docs/frontend-design-system-playbook.md`.

---

## 1. The three references at a glance

| | #10 Dropify dashboard | #11 Atlas journey canvas | #12 Mobbin browse |
|---|---|---|---|
| **Frame** | White card floating on gradient | White app card on photo gradient | Flat white page, wide grid |
| **Separation** | Fill + soft shadow, **no borders** | Fill + soft shadow, **no borders** | Fill + whitespace, **no borders** |
| **Radius** | Large (outer ~20, inner ~12) | Outer 24, panel 16, inner 12, chip 8 | Card 16-20, pill 999 |
| **Accent** | One violet | One lavender/violet | Black (mono), gray fills |
| **Type role** | Huge numbers ↔ tiny labels | Title/meta pairs, small chips | **Editorial: big bold links** |
| **Icon chips** | Solid black circles | Muted-violet line icons | Line icons + black pill CTA |
| **Signature** | Nested white-on-gray cards | Floating panel + pill toolbar | Typography-as-navigation |

**Shared DNA** (the through-line to adopt):
1. **Borderless.** Elevation and grouping come from surface-fill contrast + one soft shadow — never 1px lines.
2. **Large, layered radii.** Outer containers are generous (16-24px); nested elements step down (8-12px).
3. **One accent, used sparingly.** Violet for interactive/AI/selected; everything else is neutral so the accent *means* something.
4. **Type carries hierarchy.** Size + weight + color, not boxes or rules.
5. **Pills for actions & filters.** `rounded-full` for buttons, toggles, badges.
6. **Whitespace is the primary layout tool.** Density is low; the design breathes.

---

## 2. Token layer (portable to DigiRES DS)

These map onto existing `--surface-*`, `--border-*`, `--node-*` tokens. New additions are the **motion tokens** and a **soft-shadow scale**.

### 2.1 Surfaces
```
--surface-page      #F7F7F8   (app canvas / page bg — warm-cool neutral)
--surface-card      #FFFFFF   (primary card)
--surface-inset     #F1F1F3   (nested mini-card, chip, search pill)
--surface-tint      color-mix(in srgb, var(--accent) 8%, transparent)  (selected/hover wash)
```

### 2.2 Radius scale (layered)
```
--radius-frame   24px   (app shell / hero card)
--radius-card    16px   (panel, stat card, app card)
--radius-inner   12px   (thumbnail, nested card)
--radius-chip     8px   (tag, small control)
--radius-pill    999px  (button, toggle, badge, avatar)
```

### 2.3 Shadow scale (soft, borderless separation)
Tinted slightly cool, low-alpha, wide spread — never pure-black harsh drops.
```
--shadow-flat    0 1px 2px rgba(20,20,40,0.04)
--shadow-card    0 4px 16px rgba(20,20,40,0.06)
--shadow-float   0 12px 32px rgba(20,20,40,0.10)   (panels, menus, toolbar)
```

### 2.4 Accent
```
--accent          #7C6BF5   (violet — interactive, AI, selected)
--accent-fg       #FFFFFF
--accent-tint     color-mix(in srgb, #7C6BF5 8%, transparent)
```
> DigiRES already reserves `--node-*` for energy assets. Keep those. `--accent` is for *UI chrome* states only (selected tool, AI actions, active nav), so it never collides with domain color.

### 2.5 Type scale
```
display   28-32 / 700 / -0.02em   (hero numbers: "132", "872 mi")
title     18-20 / 600 / -0.01em   (panel/section header)
item      15    / 600            (insight title, card name)
body      13    / 400 / muted    (description, meta — clamp 2-3 lines)
label     12    / 500 / muted uppercase 0.06em  (eyebrow: "CATEGORIES")
```

### 2.6 Motion tokens (calm / Linear)
```
--ease-standard  cubic-bezier(0.4, 0, 0.2, 1)     (color, opacity, tint)
--ease-out       cubic-bezier(0.32, 0.72, 0, 1)   (enter, lift — the Vaul curve)
--dur-fast   120ms   (hover tint, color, icon)
--dur-base   200ms   (lift, reveal, press-release)
--dur-slow   320ms   (panel/dialog enter-exit, progress fill)
```
**Rule of thumb:** color/opacity → `--dur-fast`; transform → `--dur-base`; layout/enter → `--dur-slow`. Nothing on hover exceeds ~200ms. No spring, no bounce (that's the "calm" choice).

---

## 3. Interaction grammar (rest → hover → selected → focus)

Keep the four states on **different visual channels** so they never blur together:

| State | Channel | Spec |
|---|---|---|
| **Rest** | — | `--surface-card`, `--shadow-flat`, no accent |
| **Hover** | background | bg → **soft gray** `--surface-inset`, `--dur-fast` `--ease-standard`. Background only — no lift, no accent. |
| **Press (click)** | scale | **scale down on press, scale up on release** — `active:scale-[0.97]` returning to `scale-100`, `--dur-fast` `--ease-out`. A springy-feeling "push" that pops back. |
| **Selected** | accent | `--surface-tint` fill + `ring-2 ring-(--accent)`; **persists** (hover doesn't). Selection survives the press bounce. |
| **Focus-visible** | ring | `ring-2 ring-(--accent) ring-offset-2` — shared across all interactive elements |

**Press animation (the click feel):** on `pointerdown`/`:active` the element scales to `~0.97`; on release it returns to `1.0`. Drive with `transform: scale()` + `transition: transform var(--dur-fast) var(--ease-out)` so the pop-back reads as a physical push. Do **not** animate `width`/`height` — `transform` only, for GPU-smooth motion. This is the primary tactile confirmation on every button, tool, node, and card.

**Hover = soft gray only.** On pointer-over, the background shifts to `--surface-inset` (soft gray) and nothing else moves. This keeps the surface calm; the accent is reserved for the *selected* state so hover and selection never look alike.

**Reveal-on-hover** (from #11's send-arrow, #10's action buttons): secondary actions are `opacity-0` at rest → `opacity-100` on `hover`/`focus-within` over `--dur-fast`. Keeps surfaces calm; always include `focus-visible:opacity-100` for keyboard users.

**Active-tool pattern** (from #11's floating toolbar): the selected tool is a **filled `--accent` circle** with white icon; inactive tools are plain line-icon buttons. This is the single clearest "what's active" signal in the whole reference set — adopt it for the editor toolbar.

---

## 4. Component specs

### 4.1 Card (stat / content)
- `--surface-card`, `--radius-card`, `--shadow-card`, **no border**, padding 20-24.
- Header: `label` eyebrow (muted uppercase) + optional right-aligned meta/icon.
- Body: `display` number or content.
- Nested mini-cards: `--surface-inset`, `--radius-inner`, no shadow (the parent already lifts).
- Hover (if interactive): tint + 1px lift. Selected: accent ring + tint.

### 4.2 Insight / suggestion item (maps to `suggestion-panel.tsx`)
- No card border; items separated by whitespace + faint `--surface-inset` divider.
- **Impact row**: colored dot (`red` high / `amber` med / `green` low) + `label` text; optional right-aligned signal count with bar icon.
- **Title** `item` weight; **description** `body`, 2-3 line clamp with fade.
- **Tag chips**: `--surface-inset`, `--radius-chip`, `12/500`, no border; overflow → `+N` counter chip.

### 4.3 Floating toolbar (maps to `floating-canvas-toolbar.tsx`)
- White pill container (`--radius-pill`, `--shadow-float`), centered bottom.
- Active tool = filled `--accent` circle; inactive = ghost icon buttons.
- Trailing zoom cluster: `−` / `100%` / `+` (icon-buttons flanking a plain label).
- Already partially done in Phase 4 — this reference confirms the direction; add the accent-circle active state.

### 4.4 Side panel / dialog (priority surface)
- Detached floating panel: `--surface-card`, `--radius-card`, `--shadow-float`, margin from edges.
- Header: `title` + top-right icon-button cluster (AI/sparkle in `--accent-tint` `--radius-chip` square, then save/play).
- Enter/exit: `--dur-slow` + `--ease-out`, `opacity` + `translateY(8px)`. (`FormDialog` already uses the `--ease-out` curve — standardize on the token.)

### 4.5 Filter / segmented control (maps to top bar / editor toolbar)
- **Segmented toggle** (from #12 iOS/Web, #10 Light/Dark): gray track (`--surface-inset`, `--radius-pill`), active segment = white chip + `--shadow-flat`, slides on `--dur-base`.
- **Filter pills** (from #11 `Last 7 days`, #12): `rounded-full`, white fill, muted icon + `body` label; hover → `--surface-inset`.
- **Text tabs** (from #12 Latest/Popular): active = near-black + thin underline; inactive = muted; underline transitions on `--dur-fast`.

### 4.6 Badge / status chip
- `New`/`Updated`/status → gray pill (`--surface-inset`, `--radius-pill`, `12/500`).
- Domain status (`Published`/`Draft`) keeps existing DS `Badge` variants but adopts pill radius.

### 4.7 Editorial navigation (optional, from #12)
- For the dashboard's section headers / empty-state links: tiny muted uppercase eyebrow over large bold near-black links. Typography-as-navigation — high-impact, low-chrome. Good candidate for the environment list / getting-started views.

### 4.8 Collaboration cursor (from #11 — future/optional)
- Pointer + name pill: solid saturated fill, `--radius-pill`, white bold `label`, matching-color triangle. Only if multiplayer presence is ever added.

---

## 5. Mapping to current DigiRES editor work

| Reference element | DigiRES component | Status |
|---|---|---|
| Floating pill toolbar + active-tool circle | `floating-canvas-toolbar.tsx` | Phase 4 done; add accent-circle active state |
| Insights panel (impact + title + chips) | `suggestion-panel.tsx`, `properties-panel.tsx` | Refactor to borderless items + chip tags |
| Segmented Light/Dark, filter pills | editor toolbar | Adopt segmented + pill grammar |
| Curved edges + % badges | `edges/energy-edge.tsx` | Add floating pill labels on edges |
| Nested white-on-gray cards | asset cards, building nodes | Adopt `--surface-inset` nested pattern |
| Empty-state editorial links | env empty state (Phase 6) | Big bold links direction |

---

## 6. Recommended next step (agreed deliverable)

Per prior decision — **calm/Linear motion, panels+dialogs+dashboard focus, deliverable = motion-token layer + one reference component**:

1. Add §2.6 motion tokens + §2.3 shadow scale + §2.2 radius scale to `globals.css` (`@theme`/`:root`).
2. Refactor **one** component as the reference implementation — recommend the **side panel or a stat Card** (priority surface), applying §3 interaction grammar + §4 specs.
3. Review together, then roll the pattern outward.

> Everything here is analysis and specification. No component code has been changed by this document.
