---
name: DigiRES
description: A desktop window on a quiet grey ground with one framed canvas, floating panels and a single green, for planning districts and running studies on them.
colors:
  primary: "#0B6E3B"
  primary-hover: "#37885E"
  on-primary: "#ffffff"
  green-medium: "#17A957"
  green-soft: "#7EE27E"
  green-weak: "rgba(23, 169, 87, 0.10)"
  ground: "#ffffff"
  canvas: "#f7f7f7"
  surface-tint: "#f5f5f6"
  surface-pressed: "#ebebed"
  surface-hover: "color-mix(in oklab, #ebebed 30%, transparent)"
  ink: "#18181a"
  ink-soft: "#3f3f41"
  ink-muted: "#6e6e73"
  hairline: "#e5e5e7"
  hairline-subtle: "#efeff1"
  success: "#10b981"
  warning: "#f59e0b"
  danger: "#dc2626"
  info: "#0ea5e9"
  series-pv: "#e0a912"
  series-load: "#e15759"
  series-grid: "#4e79a7"
  series-battery: "#59a14f"
  series-soc: "#b07aa1"
typography:
  display:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "clamp(1.5rem, 1.25rem + 0.5vw, 1.875rem)"
    fontWeight: 700
    letterSpacing: "-0.025em"
  title:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "clamp(1.125rem, 1rem + 0.3vw, 1.5rem)"
    fontWeight: 600
    letterSpacing: "-0.025em"
  heading:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "16px"
    fontWeight: 600
    letterSpacing: "-0.025em"
  body:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.625
  label:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "13px"
    fontWeight: 500
  caption:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "11px"
    fontWeight: 400
  figure:
    fontFamily: "Be Vietnam Pro, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    fontFeature: "tnum"
rounded:
  tag: "6px"
  control: "8px"
  panel: "12px"
  dialog: "16px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  gutter: "10px"
  md: "16px"
  page: "32px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    height: "28px"
    padding: "0 10px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-outline:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    height: "28px"
    padding: "0 10px"
  button-outline-hover:
    backgroundColor: "{colors.surface-tint}"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-soft}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    height: "28px"
    padding: "0 10px"
  button-ghost-hover:
    backgroundColor: "{colors.surface-tint}"
    textColor: "{colors.ink}"
  tab:
    backgroundColor: "transparent"
    textColor: "{colors.ink-soft}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    height: "28px"
    padding: "0 10px"
  tab-hover:
    backgroundColor: "{colors.surface-hover}"
    textColor: "{colors.ink}"
  tab-current:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
  left-panel:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    width: "56px"
  left-panel-row:
    textColor: "{colors.ink-soft}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    height: "32px"
    padding: "0 8px"
  left-panel-row-hover:
    backgroundColor: "{colors.surface-hover}"
    textColor: "{colors.ink}"
  left-panel-row-current:
    backgroundColor: "{colors.green-weak}"
    textColor: "{colors.primary}"
  canvas-frame:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.panel}"
  floating-panel:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
  card:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
  badge:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink-soft}"
    typography: "{typography.caption}"
    rounded: "{rounded.full}"
    padding: "2px 10px"
---

# Design System: DigiRES

## Overview

**Creative North Star: "The Planning Workbench"**

DigiRES looks like a desktop window with one work surface in it. The window ground is Quiet Tint, a grey a step off white. A single framed canvas fills it, with a hairline border and 12px corners. Panels float over the canvas as white surfaces with a hairline edge and no shadow. The drawing on the canvas, the site as a diagram on a faint measuring grid or as buildings on a street map, is the picture; the chrome around it stays quiet.

The system is neutral grey and near-black ink with one green, `#0B6E3B`, the brand colour. Green marks the thing that is selected and the one action that starts work. Controls are small (28px bars, 8px corners) and type is three fixed steps (11, 13 and 16px) set in one sans family. It is dense on purpose: a planner keeps several environments open as tabs and reads a lot at once.

This is the world pinned by the owner (ADR 0015, decisions 5 to 8): "keep previous one", the workbench look. The structure follows three references the owner chose: the header follows Tern, the environment view follows Dify's source, and the two panes follow the owner's split-pane picture. A 36px header carries the account and the tabs; below it the environment pane and, when open, the AI agent pane stand side by side. Inside an environment's tab a left panel floats on the environment pane; Home has no left panel and is a start page. The owner rejected navigation pills in the top bar. The look was left as it was.

**Key Characteristics:**
- Quiet grey ground, one framed canvas, floating panels edged by a hairline. No shadows anywhere.
- Green is for the selected thing and the primary action. Focus is drawn in ink, so green keeps that meaning.
- 28px controls and 32px left-panel rows with 8px corners; 12px corners on panes, panels and cards; 16px on dialogs.
- One family (Be Vietnam Pro). Labels and figures use the same sans; figures keep equal-width digits.
- Depth is white on grey plus hairlines; there is no shadow. Motion is short and functional: the left panel's width eases over 200ms, the editor's tool panel fades in, the agent pane slides in; all of it stops under reduced motion.

## Colors

A neutral ramp of whites and cool greys, near-black ink, and one green. Status colours and chart series are separate vocabularies and never stand in for the brand green.

### Primary
- **Workbench Green** (#0B6E3B): the primary button fill, the text and icon of the current left-panel row, the tile at the top of the left panel, the AI agent button while its pane is open, link and active text. White text on it is 6.35:1. Hover mixes it 82% with white (#37885E).
- **Signal Green** (#17A957): the lighter accent. Its 10% wash (`green-weak`) is the fill of the selected state and the brand badge; text on that wash is Workbench Green.
- **Pale Leaf** (#7EE27E): the softest accent; it appears mainly in the dark theme (selected borders, focus ring tint).
- **Text selection:** selected text is tinted with the medium accent (`--accent-background-medium`) at 32%, in place of the browser default.

### Neutral
- **Window White** (#ffffff): the left panel, the agent pane, cards, floating panels, table surfaces, and Home's page inside its pane.
- **Canvas Grey** (#f7f7f7): the framed environment pane.
- **Quiet Tint** (#f5f5f6): the window ground (behind the header and between the panes), Home's AI bar and rail blocks, secondary buttons, ghost and outline hover, code chips. In the header, ghost hover is black at 5% (white at 10% in the dark theme) so it shows on the tint.
- **Pressed Grey** (#ebebed): the second step of the neutral ramp; source of the hover wash; the fill of the tab in view in the header.
- **Hover Wash** (`color-mix(in oklab, #ebebed 30%, transparent)`): hover on header tabs, left-panel rows and table rows. Translucent, so it reads the same on white and on the canvas.
- **Ink** (#18181a): text, the focus ring in the light theme.
- **Soft Ink** (#3f3f41): idle tab and left-panel text.
- **Muted Ink** (#6e6e73): captions and secondary text; 5.0:1 on white, the weakest text still above 4.5:1.
- **Hairline** (#e5e5e7): borders on the canvas, cards, fields, outline buttons. **Fine Hairline** (#efeff1) is for floating-panel edges where one is wanted, dividers and the canvas grid.

### Status and series
- Success #10b981, warning #f59e0b, danger #dc2626, info #0ea5e9: used as a 12 to 14% tint fill, a 26 to 28% border and a deepened text colour (badges, alerts), never as page colour.
- Chart lines: PV #e0a912, load #e15759, grid #4e79a7, battery #59a14f, state of charge #b07aa1; extra lines follow the Tableau ten in `--series-cat-1` to `-10`. Asset nodes carry their own colours (`--node-*`).

### Dark theme
The dark theme keeps the app's earlier graphite-green neutrals (`--graphite-*`) and a lighter green for text (#5FD08A). Shape and type of the workbench look apply there; its colours were not redone and are not part of this record.

### Named Rules
**The Selected Green Rule.** Green means selected, active or the one primary action on a screen. It does not decorate headings, backgrounds or charts.

**The Ink Focus Rule.** In the light theme the focus ring is ink (#18181a), 2px, so that green stays free to mean selected.

## Typography

**Display, body and label font:** Be Vietnam Pro (with -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial), self-hosted in weights 300 to 700.
**Mono:** Geist Mono is still loaded for code and a few older screens; under the workbench look labels and figures do not use it.

**Character:** A friendly, round-shouldered sans at small sizes. The size steps are fixed in px rather than scaling with the window, which keeps the dense bars stable.

### Hierarchy
- **Display** (700, 24 to 30px fluid, tight tracking): the largest page heading.
- **Title** (600, 18 to 24px fluid, tight tracking): page titles.
- **Heading** (600, 16px, tight tracking): section headings and subheads.
- **Body** (400, 13px, relaxed leading): rows, form text, table text at its largest, navigation. Keep running text near 65 to 75ch.
- **Label** (500, 13px): buttons and the tab in view in the header. The current left-panel row and the name at its top are semibold (600).
- **Caption** (400, 11px, muted ink): the "Environment" or "Workspace" line under the name in the left panel, table cells and meta text, badge text. 11px is the smallest size in use.
- **Figure** (400, 13px, tabular digits): KPI values, prices, durations, table numbers. Same family as the text.

### Named Rules
**The One Family Rule.** Labels, names and figures are set in the same sans as the text, sentence case, with `tabular-nums` on numbers. The mono is for code only.

## Layout

The window is a column: a 36px header on the ground, then a row of two panes. Gutters are 10px: the header has 10px side padding, the row leaves 10px at the left, right and bottom of the window, and the two panes are 6px apart.

The header has three parts. At the left, the account avatar (a 28px button, no name). Next to it, the tabs: a pinned Home tab, a divider, one tab per open environment, then a plus that leads to the list of environments. Tabs scroll sideways inside their own strip, with the cut-off ends fading out, so Home, the plus and the controls at the right stay in place. At the right, 28px icon-only controls: search (opens the command palette), datasets, docs, notifications and the AI agent button, which hides itself while the editor's tools strip is on the page (the strip then holds that button); datasets and docs hide below 768px. Page changes are announced to screen readers.

The environment pane is the framed canvas: Canvas Grey, a hairline, 12px corners. It sets `--side-w`, the room the left panel takes: 0px on Home, 4rem in an environment (the rail), 15.5rem from 1024px when the user opens the list. `--side-w` is a registered length that eases over 200ms, so the panel's width and every offset that reads it move together; the panel's labels stay rendered and are clipped by the row, so rail and list are one layout at two widths. Ordinary pages start after the panel and scroll inside the pane.

The left panel exists only inside an environment's tab. It floats on the pane 4px from its edges: a 56px icon rail, or from 1024px a 240px list when the user opens it; it starts as the rail. At its top are the open or close toggle (from 1024px) and a green 32px tile with the environment's name and the word "Environment". Groups follow, split by hairlines, as 32px rows with 16px icons and 8px side padding, 2px apart: Energy system, Forecasting, Optimization; then Logs, Comparison; then Monitoring. At the foot is Docs.

Home has no left panel. On its white page the AI bar (up to 42rem, Quiet Tint, 12px corners, no border) sits centred on top; typing in it opens the agent pane with the same text. Below, from 1024px, a 264px rail beside the result, both ending on one line. The rail is two Quiet Tint blocks with no border, 8px apart: Recent environments (vertical tabs, newest run first, at most 40% of the rail, "Show more" after five) and Configuration (the Run and Building pickers, then "Run settings": engine and algorithm as violet tags, scope with its icon, horizon, time step, finished and solve time, label at the left and value at the right, units in muted ink). The result is a hairline-framed area: the run's name and badge, a line saying what the chart shows, Open result and a More menu (Open environment, All runs, New run), the dispatch chart of one building in kW without a legend rule, then the run's figures in a row of four with their units muted. Its result is read only for the run on show. An environment with no run shows what it is and a New run action. The other Home pages (Forecasting, Optimization, Schedules and the rest) have no navigation list of their own.

The AI agent pane stands at the right of the environment pane from 1024px: a quarter of the window and at least 320px wide, two fifths when expanded, framed like the environment pane. Below 1024px it lies over the page with a hairline at its left edge and no shadow. Closed, it is gone and the environment pane takes the full width; whether it is open is remembered in the browser.

A nested page has a breadcrumb with 32px side padding. The environment editor draws its own grid (72px, fine hairlines) that fills the whole pane and runs behind the left panel. Its floating controls start right of the panel: the action row 14px from the top (the status badge at the left; New run, More and Publish at the right, 28px high), the tools strip under it at 56px, the view switch at the bottom left, and the building inspector or node properties panel at the top right from 56px down, 400px wide. The editor's tools are one vertical strip at the top left of the canvas, beside the left panel: Installed, Components (diagram view only), Communities, Templates, a divider, then the AI agent button (filled green while the pane is open). The chosen tool's 256px panel stands 8px to the right of the strip, level with its top, and grows downward to at most 56px from the bottom of the canvas; its list scrolls inside. Installed, the summary of what is on the site, is open from 640px when the editor loads and closes only from its own button; the other panels also close on a click on the canvas. The strip is not drawn while the run panel is open, in the network view, or while the editor is still loading; the header's AI agent button is then the one to use.

The editor's map view replaces the grid with a tilted street map. The site's buildings stand on it as outlined 3D shapes: the community colour for members, grey for a building in no community, Workbench Green for the selected one. The city around them is drawn in the surface colour with faint outlines. Each building has a name pill above its roof (22px high, 11px text, one small square per asset type after the name); past 10 buildings only the selected one is named. A bar at the bottom centre holds the one map action, placing or moving the selected building, and lists the buildings that are not on the map yet. The zoom stack keeps its bottom right corner, with the map credit to its left.

Spacing in use is 4, 8, 10, 16 and 32px; there is no larger scale.

## Elevation & Depth

Depth is fill and hairlines; the owner's rule is "never use shadow". A floating panel (the left panel, the tools strip and its panel, the editor's inspector, toolbar pills, dialogs) is a white surface over the canvas with one 1px hairline edge. Everything that sits flat in the page, cards, tables, fields, outline buttons, carries a 1px hairline too. The environment pane and the agent pane are framed by a hairline.

### Shadow Vocabulary
- **Float** (`box-shadow: 0 0 0 1px var(--border-default)`, the `shadow-float` utility): a 1px hairline ring with no offset and no blur, on every floating surface, in both themes. `--shadow-sm`, `-md` and `-lg` are aliases of it.
- There is no drop shadow in the product.

### Named Rules
**The One Edge Rule.** A surface has exactly one hairline: either the float ring or its own border, never both. A surface that already has a border (dialogs, menus, the communities panel) does not take `shadow-float`.

## Shapes

Corners come in four sizes, and the size says what the thing is: 6px for small tags, 8px for controls (buttons, fields, header tabs, left-panel rows and toggle, menu items), 12px for panes, panels, cards and the left panel itself, 16px for dialogs. Buttons are rounded rectangles; the stylesheet overrides the old pill shape unless an element opts in with `data-round`. Badges and status pills are fully round. Icons are Lucide line icons at 14px in header controls and 16px in the left panel, always with an accessible name when they stand alone.

## Components

Characters: small, flat, ink on white; green only where something is chosen.

### Buttons
- **Shape:** 8px corners, 28px high in the bars (`size="bare"` with the shared control classes), 13px medium text, 14px icons, 10px side padding.
- **Sizes:** every size is 28px (`default`, `sm`, `icon`, `icon-sm`), and so are fields, select triggers, input groups, the toolbar search and the small segmented control (2px inset round 24px items); `sm` only uses the smaller text, for page-header actions and toolbars. `lg` (44px) is the one exception. Call sites do not set their own control height.
- **Primary:** green fill, white text, hover mixes toward white. One per screen, such as Publish or the run action.
- **Outline:** transparent with a hairline, ink text; hover fills Quiet Tint. For New run and More.
- **Ghost:** no surface, soft ink text; hover fills Quiet Tint and darkens the text. For the search icon, Data, Docs, Agent, close and collapse.
- **Secondary:** Quiet Tint fill; the primitive's variant, not used in the bars.
- **Focus / press:** ring in ink, 2px; colour changes take 150ms; pressing scales to 0.96, switched off under reduced motion. Loading shows a spinner and disables the button.

### Header tabs and account
- **Tabs:** 28px, 8px corners, 13px text. Home is a 28px square with a 14px house icon and no word; "Home" is its name for screen readers and its tooltip. On a Home page it leads to the dashboard, and from an environment it returns to the last Home page. Idle is soft ink on nothing; hover fills the Hover Wash; the tab in view is a chip filled with Pressed Grey, with ink text at medium weight and no border (`aria-current="page"`). Environment tabs are 80 to 112px wide (up to 176px from 640px), the name truncates, and a 20px close button shows always on the tab in view and on hover or focus on the others. A hairline divider separates Home from the environment tabs; a 28px plus at the end leads to the list of environments.
- **Account:** the avatar button at the left opens a panel 8px below it, with a hairline: name and email, Settings, Theme (Light, Dark, System), Sign out, a divider, the workspace in use, a divider, then New environment, Switch workspace (a submenu) and Manage workspaces.
- **AI agent button:** the last icon of the header's right controls, filled Workbench Green with a white icon while the pane is open. It is always rendered and hides itself with CSS while the editor's tools strip is on the page; there is no check of the page address.
- **Narrow windows:** the strip scrolls sideways; datasets and docs hide below 768px.

### Left panel
- **Shell:** only in an environment's tab. White, 12px corners, hairline edge, no shadow, 4px from the pane's edges; a 56px rail or, from 1024px when opened, a 240px list. Its width follows `--side-w` and eases with it.
- **Top:** the toggle (32px, 8px corners), then a 32px Workbench Green tile with 8px corners and a white icon, the name in 13px semibold and "Environment" in 11px muted ink, then a hairline.
- **Rows:** 32px, 8px corners, 16px icon, soft ink when idle with the Hover Wash on hover. The current row has the Selected Wash (Signal Green at 10%) with Workbench Green text at semibold (`aria-current="page"`). Groups are split by hairlines.
- **Foot:** Docs, as a plain row.
- **Rail:** icons only; the labels stay in the page, clipped by the row, and are readable to screen readers and as tooltips.

### Vertical tabs
- A list of choices in a column (Home's environments, the settings sections): rows with 8px corners and soft ink, the Hover Wash gliding between rows on hover, and the selected row in the Selected Wash with Workbench Green text at semibold, no border.

### Editor tools strip
- **Strip:** a white vertical bar at the top left of the canvas, 8px corners, hairline edge, with 28px tool buttons (6px corners, 15px icons): Installed, Components (diagram view only), Communities, Templates, a hairline divider, then the AI agent button. The open tool has the Selected Wash and green icon; the AI agent button is filled Workbench Green while its pane is open. The strip is absent when the run panel is open or in the network view.
- **Panel:** the chosen tool's panel (256px) stands 8px to the right of the strip, level with its top, and grows down only, to at most 56px from the bottom of the canvas, with its list scrolling inside. It fades and shifts in over 200ms, not under reduced motion. One panel shows at a time: Installed (the site's totals per kind, label left and value right, each kind's icon in a 20px square with 4px corners in the soft tint of its asset chip) is the one open when the editor loads.

### Cards / Containers
- **Corner style:** 12px. **Background:** white. **Border:** 1px hairline; no shadow by default. Interactive cards darken the border on hover; selectable cards turn the border green with a tint and a check. Hover does not change the fill.
- **Padding:** set by the page, not by a shared token.

### Floating panels
- White, 12px corners, hairline edge, no shadow: the left panel, the editor's tools panels (256px, the Installed and Components panels among them), the building inspector and the node properties panel (400px each), the canvas toolbar and the selection bar. In the editor they float 10px in from the pane edge, right of the left panel; the action row sits at 14px from the top, and the tools strip and the right-hand panels start 56px from the top, under it. The row (status badge, New run, More, Publish) is not a panel: its outline controls take a white fill so they read on the canvas. Below 640px the Installed panel starts closed, the canvas toolbar is hidden and New run shows its icon only.

### Badges
- Fully round, 11px medium text, 1px tinted border and a 12 to 14% tinted fill with a deepened text colour. Status words are fixed (draft, published, queued, running, completed, failed, paused, cancelled, warning, pending), each mapped to one tone: neutral, success, info, brand (running), danger or warning.
- **Tags:** a name that is not a status (Home's engine and algorithm) takes the violet tone (`market_price`), 4.74:1 at 11px; it stays distinct from the info tone of Queued.
- **Environment types:** on the environment cards each type is a tag with its icon in its own tone: Building blue (`electric_demand`), Energy community violet (`market_price`), Grid network orange (`heat_demand`). The status beside it keeps its lifecycle tone and dot.
- **Tone text:** each tone's text takes the largest share of its colour that keeps 11px text at 4.5:1 or more on its fill on white: blue 72% (5.0:1), yellow 50% (4.67:1), violet 82% (4.75:1), orange 66% (4.59:1); status tones success 62% (4.63:1), warning 56% (4.66:1), info 66% (4.54:1), danger 78% (4.84:1). Brand is 5.71:1 and neutral 10.51:1. In the dark theme every tone measures 6.4:1 or more.

### Tables
- 11px text, a white header with a hairline under it that stays pinned while rows scroll, a hover wash that glides between rows, and a frame (hairline, 8px corners) only when the table stands alone.

## Do's and Don'ts

### Do:
- **Do** use the shared control size in bars: 28px high, 8px corners, 13px medium text, 14px icons.
- **Do** keep one primary (green) button per screen and make the rest outline or ghost.
- **Do** mark the selected thing with Workbench Green: the 10% wash and green semibold text for the current left-panel row, and a filled green AI agent button while its pane is open. Use Canvas Grey and a hairline for the tab in view.
- **Do** give a floating panel the float hairline ring and no border of its own; let a flat card use its hairline border.
- **Do** set labels and figures in the sans, sentence case, with equal-width digits on numbers.
- **Do** build new interface from `@/components/ui` primitives and the semantic tokens in `globals.css` and `workbench-look.css`; the code wins where `docs/frontend-design-system-playbook.md` disagrees.
- **Do** keep text at 11, 13 or 16px, and keep muted text at #6e6e73 or darker on white.

### Don't:
- **Don't** add a drop shadow, or a second hairline on a surface that already has one.
- **Don't** use green for headings, decoration, backgrounds or chart series.
- **Don't** change the fill of a card on hover.
- **Don't** put a different corner size on a control than 8px, or on a panel than 12px, to suit one screen.
- **Don't** let the header or its tab strip wrap or overflow the window: tabs scroll inside their strip, and datasets and docs hide at the stated width.
- **Don't** put navigation pills in the header or give the left panel a column of its own; it floats on the environment pane.
- **Don't** rely on colour alone for state; badges carry words and rows carry `aria-current`.
