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
    rounded: "{rounded.control}"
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

The environment layout remains the desktop workbench pinned in ADR 0015: a 36px account/application-tab header above the environment pane and optional right AI pane. Environment navigation floats inside the canvas as a collapsible left rail; editor tools retain their vertical strip beside it. Resource content such as dataset previews opens in the center. Redesigns of the building inspector do not change this shell.

**Key Characteristics:**
- Quiet grey ground, one framed canvas, floating panels edged by a hairline. No shadows anywhere.
- Green is for the selected thing and the primary action. Focus is drawn in ink, so green keeps that meaning.
- 28px controls and 32px navigation rows with 8px corners; work panes and inspectors use 12px corners, dialogs 16px.
- One family (Be Vietnam Pro). Labels and figures use the same sans; figures keep equal-width digits.
- Depth is neutral surfaces and hairlines; no shadow. Motion is short and functional, with reduced-motion support.

## Colors

A neutral ramp of whites and cool greys, near-black ink, and one green. Status colours and chart series are separate vocabularies and never stand in for the brand green.

### Primary
- **Workbench Green** (#0B6E3B): the primary action, current navigation row, selected controls and active agent button. White text on it is 6.35:1. Hover mixes it 82% with white (#37885E).
- **Signal Green** (#17A957): the lighter accent. Its 10% wash (`green-weak`) is the fill of the selected state and the brand badge; text on that wash is Workbench Green.
- **Pale Leaf** (#7EE27E): the softest accent; it appears mainly in the dark theme (selected borders, focus ring tint).
- **Text selection:** selected text is tinted with the medium accent (`--accent-background-medium`) at 32%, in place of the browser default.

### Neutral
- **Window White** (#ffffff): agent pane, cards, centered content dialogs, tables and Home's page.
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
Dark mode uses the graphite scale to separate layers: the canvas is graphite-950, panels and cards are graphite-800, and secondary and hover surfaces use graphite-750/700. Translucent hairlines separate surfaces without doubling edges. Selected rows use the green wash with accent text; neutral surfaces do not use green as their base colour.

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
- **Label** (500, 13px): buttons, navigation and the tab in view in the header.
- **Caption** (400, 11px, muted ink): table metadata, context text and badges. 11px is the smallest size in use.
- **Figure** (400, 13px, tabular digits): KPI values, prices, durations, table numbers. Same family as the text.

### Named Rules
**The One Family Rule.** Labels, names and figures are set in the same sans as the text, sentence case, with `tabular-nums` on numbers. The mono is for code only.

## Layout

The window is a column: a 36px header on the ground, then a row of two panes. Gutters are 10px: the header has 10px side padding, the row leaves 10px at the left, right and bottom of the window, and the two panes are 6px apart.

The header has three parts. At the left, the account avatar (a 28px button, no name). Next to it, the tabs: pinned Home, open environments and open resources. The plus reveals a launcher on hover or keyboard focus; clicking or tapping pins it open. It links to Environments, Datasets, Documents, Forecasting algorithms and Optimization algorithms. Resources open as application tabs, not right-hand panels. Tabs scroll inside their strip. Search, notifications and the AI agent button stay at the right; the agent button hides while the editor's tools strip supplies it. Page changes are announced to screen readers.

The environment pane is the framed canvas: Canvas Grey, one hairline, 12px corners. It sets `--side-w`: 0px on Home, 4rem for an environment's icon rail, or 15.5rem from 1024px when expanded. Navigation floats inside the pane; ordinary pages and canvas controls respect that width. Registered length transitions keep the rail and offsets synchronized.

Editor tools retain their vertical strip beside the navigation rail. Installed, Communities, Templates and the draggable Components palette slide out beside the strip without blocking the canvas. Dataset preview opens a centered dialog.

Home's prompt is a stable, in-flow input above the results. It grows only with typed text, up to a bounded height, rather than overlaying the result. Its footer holds current viewing context, Examples, New chat and Send. Examples populate the field without sending; Enter sends, Shift+Enter adds a line, and IME confirmation does not send. Failed sends retain the draft. The result chart has a stored-day picker and previous/next controls, disabled at the bounds.

The AI agent floats on the right of the environment pane, 10px inside it, as two white pieces 8px apart: the conversation above, the composer below, each with a 16px corner and one hairline. It is 28% of the window wide, between 340px and 440px (two fifths, up to 720px, when expanded). Below 1024px the same two pieces float over the page, 8px from the window. An empty conversation is no taller than its words. The pane under it never changes size when the agent opens or closes: the map runs behind it, and everything that stands at the right edge (toolbar, zoom stack, inspector) moves aside by `--agent-w`. Full view is one surface over the whole pane. Whether the agent is open is remembered in the browser.

In the pane, answers are plain text on one left edge with their tool rows; only what the user wrote sits in a bubble, in ink. The steps of a run stay open while the agent works and fold under one line ("Worked for 9s · 3 steps · 1 failed") once it has answered. A step says what it does and then what it did, and has a 16px mark: a green tick, a red cross, a turning ring while it runs. A finished forecast is shown as a card with the error at 26px, how it compares with the nomination, and the last week of the series as a chart; its surface runs from a light green when it beats the nomination and from grey otherwise. Every other card is a grey tray with a 32px title row and a white sheet 4px inside it (12px corner outside, 8px inside). One open question stands by itself and is answered with one click; several are tabs. The composer is a 16px frame with 8px around its 28px controls: model and effort at the left, each with its own menu; the context ring and Send at the right. The field is one line until more is written. The ring shows the count the agent itself reports, turns amber from 75% and red from 90%, and is absent while there is none. Send is green only when there is something to send. In full view an empty conversation stands in the middle of the page, with the suggested prompts under the field; from 1024px the past conversations stand in a 256px list beside the chat, which the history button closes.

A nested page has a breadcrumb with 32px side padding. The environment editor starts on the map, including an empty environment. Its action row offers status, New experiment, More and Publish, with 28px controls. More includes Create template, with matching action heights. The building inspector starts with the building name, its adjacent type badge and address. Pencil buttons open the identity fields for editing. Each installed asset has an expandable row with separate equipment settings and data sources; optimization results remain below. There is no building-switch dropdown; selecting another building on the canvas opens that building. Unsaved edits are guarded.

Experiment rows identify their building or community target and display the actual run's status and KPIs. Persistent simulation identifiers remain an API detail. Forecast sources select an algorithm and input data, run in place and display the returned line chart. Annual simulation-profile imports still require valid full-year data; shorter forecasts are not silently extended.

The map uses light community and neutral building tints with a stronger selected outline. Clicking any mapped footprint selects it; right-click offers Add and configure for a new building, or the registered building's existing actions. Creation saves the footprint's location and opens its inspector. Search is a small icon in the unchanged vertical toolbar; its address field opens only on demand. Detailed 3DBAG geometry follows the viewport within the Netherlands; elsewhere available OpenStreetMap footprints and heights remain selectable. Coverage is data-dependent, not a promise of detailed worldwide 3D.

Spacing in use is 4, 8, 10, 16 and 32px; there is no larger scale.

## Elevation & Depth

Depth is fill and hairlines; the owner's rule is "never use shadow". A floating panel (the left panel, the tools strip and its panel, the editor's inspector, toolbar pills, dialogs) is a white surface over the canvas with one 1px hairline edge. Everything that sits flat in the page, cards, tables, fields, outline buttons, carries a 1px hairline too. The environment pane is framed by a hairline, and so is each piece of the agent.

### Shadow Vocabulary
- **Float** (`box-shadow: 0 0 0 1px var(--border-default)`, the `shadow-float` utility): a 1px hairline ring with no offset and no blur, on every floating surface, in both themes. `--shadow-sm`, `-md` and `-lg` are aliases of it.
- There is no drop shadow in the product.

### Named Rules
**The One Edge Rule.** A surface has exactly one hairline: either the float ring or its own border, never both. A surface that already has a border (dialogs, menus, the communities panel) does not take `shadow-float`.

## Shapes

Corners communicate role: 6px small tags, 8px controls and navigation, 12px panes and inspectors, 16px dialogs. Badges are fully round. Icons use Lucide with accessible names when standing alone.

## Components

Characters: small, flat, ink on white; green only where something is chosen.

### Buttons
- **Shape:** 8px corners, 28px high in the bars (`size="bare"` with the shared control classes), 13px medium text, 14px icons, 10px side padding.
- **Sizes:** every size is 28px (`default`, `sm`, `icon`, `icon-sm`), and so are fields, select triggers, input groups, the toolbar search and the small segmented control (2px inset round 24px items); `sm` only uses the smaller text, for page-header actions and toolbars. `lg` (44px) is the one exception. Call sites do not set their own control height.
- **Primary:** green fill, white text, hover mixes toward white. One per screen, such as Publish or the run action.
- **Outline:** transparent with a hairline and neutral hover fill. Used for New experiment and More.
- **Ghost:** no surface, soft ink text; hover fills Quiet Tint and darkens the text. For the search icon, Data, Docs, Agent, close and collapse.
- **Secondary:** Quiet Tint fill; the primitive's variant, not used in the bars.
- **Focus / press:** ring in ink, 2px; colour changes take 150ms; pressing scales to 0.96, switched off under reduced motion. Loading shows a spinner and disables the button.

### Header tabs and account
- **Tabs:** 28px high with 8px corners and 13px text. Home is a pinned icon tab. Environment and resource tabs have truncated labels and individual Close buttons; the active tab and hovered or focused tabs expose Close. On macOS desktop, Command+W closes the active tab and keeps the window open. The strip scrolls within the header. Resource routes deep-link and survive reload; switching accounts resets the open tabs. The plus launches Environments and the four resource pages.
- **Account:** the avatar keeps its fill on hover and gains a border. Its menu opens below it and contains the account, theme, sign-out and workspace actions.
- **AI agent button:** the last icon of the header's right controls, filled Workbench Green with a white icon while the pane is open. It is always rendered and hides itself with CSS while the editor's tools strip is on the page; there is no check of the page address.
- **Narrow windows:** the tab strip scrolls without wrapping; the plus remains available by click or tap.

### Environment navigation
- Keep the existing floating left rail: icons by default, expandable labels from 1024px, no extra navigation row above the canvas.
- Links preserve Energy system, Forecasting, Optimization, Logs, Comparison, Monitoring and Docs.
- Current route uses selected wash and accent text. Home has no environment rail.

### Vertical tabs
- A list of choices in a column (Home's environments, the settings sections): rows with 8px corners and soft ink, the Hover Wash gliding between rows on hover, and the selected row in the Selected Wash with Workbench Green text at semibold, no border.

### Editor tools
- **Strip:** the existing vertical group of 28px controls beside the environment rail. Every selected tool uses the same accent treatment, including the agent.
- **Content:** tools begin closed and slide out alongside the strip. Components remains draggable; the open panel does not block the rest of the canvas.
- The strip is absent while the experiment panel is open or in network view.

### Cards / Containers
- **Corner style:** 12px. **Background:** white. **Border:** 1px hairline; no shadow by default. Interactive cards darken the border on hover; selectable cards turn the border green with a tint and a check. Hover does not change the fill.
- **Padding:** set by the page, not by a shared token.

### Floating panels
- Floating editor surfaces retain a single hairline and no drop shadow. The building inspector is 400px wide below the action row, bounded by the viewport. Dataset viewing uses a centered dialog rather than a side sheet. Installed starts closed.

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
- **Do** use green for the selected control, current navigation and the primary action. Keep the application tab neutral.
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
- **Don't** redesign the environment shell while changing the building inspector. Keep dataset previews centered without moving the navigation rail or tool strip.
- **Don't** rely on colour alone for state; badges carry words and rows carry `aria-current`.
