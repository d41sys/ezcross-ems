# 0015. Desktop Design System: Brand Styles on Existing Primitives

The desktop app gets its own design system: a defined set of brand styles on the component primitives the app already uses, laid out like the desktop app designed earlier. Decided by the owner on 2026-11-18 (issue #260).

## Context

The app's design system is shared with the IoE platform today: all 41 component files in `ioe-digires/frontend/components/ui` have a same-named file in `frontend/components/ui`, 27 are byte-identical, and the font and corner-size tokens are the same. It is built on the shadcn pattern (Radix primitives, Tailwind CSS 4). Counts and sources are in `docs/research/platform/design-system.md` section 1.

The owner's statements, in order:

- "we have to create new design system, do not use the same as ioe-platform. We building the desktop app"
- "you do not have to build from scratch, you can reuse primitives like shadcn or whatever UI for Agents to save time, but you have to have a set of style we need for branding, the green is okay. Basically, the layout should follow the desktop app we design before."
- "I want to have to UI look like this", with a screenshot of another product's operations screen: a white frame, one large canvas, panels floating over it, near-black text and one accent colour.
- "I choose A + green", after seeing a prototype of that look in two layouts (A: floating panels; B: the `desktop/` prototype's docks) and two accents (green; the screenshot's orange).
- "update all components design like the new 3d environment design [...] you do not really keep the sidebar and topbar, just feel free to redesign it" (2026-11-19), after the look was built on the environment page.

## Decision

1. **Own design system.** The desktop app has its own design system. It is not the one shared with the IoE platform.
2. **Not from nothing.** It reuses existing primitives: the shadcn pattern the app already has, and an existing agent interface kit where that saves time.
3. **A defined set of brand styles.** The green stays as the brand colour.
4. **Layout.** The layout follows the desktop app designed earlier: the owner's `desktop/` prototype (confirmed by the owner on 2026-11-18). ADR 0008 names its regions: a sidebar (workspaces, agent sessions), a main area that shows either the agent chat or an open page, approval and question cards, and a status line. The prototype's planning studio adds three docks: environment tree, Inspector and Agent, and analysis. Its sizes are listed in `docs/research/platform/design-system.md` section 3.1, because the prototype is not in the repository. The window itself is Electron (ADR 0012), not the native window of ADR 0008.
5. **Workbench layout: floating panels over one canvas.** The workbench page is a top bar and a canvas that fills the rest of the window. Panels float over the canvas: a summary card top left, the Inspector top right, an icon rail on the right edge, and view and zoom controls in the bottom corners. Floating panels have a shadow and no border; flat controls have a border and no shadow. Layout B, with the docks of decision 4 (tree 232 px, right dock 352 px, bottom dock 200 px), was shown next to it and not chosen.
6. **Accent: the green**, `#0B6E3B`, the app's present `--accent-background-strong`. It marks the selected asset, its flow on the map and active controls. The orange was not chosen.
7. **The look applies to every page, and the old sidebar and top bar are not kept** (owner, 2026-11-19). The shell was left to the implementer. What was built: one 48 px top bar with text navigation, the current page marked by a green line, and the page inside one framed canvas. Inside an environment the bar shows that environment's pages. This shell is the implementer's choice, not a decision of the owner; it can be changed without amending this record.
8. **Each open environment is a tab, and Datasets and Docs are panels** (owner, 2026-11-19: "For every desktop app, each environment is a tab, we should do the same. data and doc should be panel"). The tabs sit at the left of the top bar after a Home tab, return to the page of the environment that was open last, and are remembered between sessions. Datasets and Docs slide in from the right over the page that is open; `?panel=data` and `?panel=docs` in the address open them, and the old `/datasets` and `/docs` addresses redirect there. Where the tabs sit, that the panels cover the page instead of sitting beside it, and their widths were the implementer's choice.

![The chosen look: layout A with the green accent](../research/platform/prototype-260-workbench-look/variant-a-green.jpg)

The picture is a throwaway prototype (branch `prototype/260-workbench-look`) and every number in it is fixture data.

## Not decided

- Sizes, type scale and corner sizes. The chosen prototype is the starting point: text at 11, 13 and 16 px, 28 px buttons and fields with 7 px corners, a 48 px top bar, a 288 px Inspector, 12 px corners on panels. Its 11 px step is below the 12 px minimum proposed in `docs/research/platform/design-system.md` section 3.
- The font. The prototype uses the operating system's font.
- Where the environment tree, the Agent and the analysis dock of decision 4 go in the chosen layout. The prototype shows the Inspector only.
- Where workspaces and agent sessions of decision 4's sidebar go in the long run. With decision 7 the workspace switch and the Agent button sit in the top bar.
- Whether the 74 existing component names are kept and restyled, or a second library is built on the same primitives (routes A and B in the research, section 4). Work is planned on keeping the names until the owner says otherwise.
- Which agent interface kit, if any.
- Whether primary buttons stay green. The chosen prototype shows them near-black, with green as the accent only.
- What `ioe-digires` does with the shared files.
- Whether small labels and figures stay in one type family. Under the look they are set in the sans with equal-width digits; the older screens used an uppercase monospace for them. This was the implementer's choice.

## Consequences

- With the same primitives and the same green, the difference from the IoE platform has to come from sizes, type, shapes and layout. The research measured the present values: 40 px default controls, pill-shaped default buttons, text size that changes with window width.
- `docs/research/platform/reuse-inventory.md` row I1 marked the design system "keep"; it now says "adapt". If the component names are kept, ADR 0011 (grow the platform out of the current app) holds as it is: the components are changed in place. A second library next to the old one would need ADR 0011 amended.
- ADR 0008 said "no second design system": its native window read the same tokens as the web interface. That window was replaced by ADR 0012, so the clause no longer has a second renderer to apply to. Within this app, web and desktop builds still share one set of tokens.
- A ready-made styled kit that replaces the whole component layer (route C in the research) does not fit decision 2.
- The chosen look was built on the existing components without editing a component file, so decision 2 holds for it. Colours, corners and text sizes came from token overrides; button, switch and card sizes are fixed in the components' classes and were overridden by class. The token overrides must sit at the root of the page: tooltips and menus render outside a wrapper element and keep the old tokens.
- White text on the green is 6.35:1 (WCAG formula, calculated from the hex values), above the 4.5:1 that small text needs. White on the orange was 3.38:1.
- In the chosen layout the Inspector covers part of the canvas instead of sitting beside it. In a 1100 by 700 px window nothing overflows sideways and the Inspector scrolls inside its panel.
- With decision 7 component files were edited in place (the stat figure and the page header's row of figures), the sidebar component was deleted, and pages lost their own header bands. Shape and type of the look now apply in the dark theme too; its colours are still the app's earlier dark tokens.
