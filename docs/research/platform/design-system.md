# A design system for the desktop app: evidence and options (2026-11-18)

> **Status: evidence for a proposal.** The owner's directions of 2026-11-18 are recorded in [ADR 0015](../../adr/0015-desktop-design-system-on-existing-primitives.md): the desktop app gets its own design system; it reuses existing primitives and is not built from nothing; it has a defined set of brand styles and the green stays; the layout follows the desktop app designed earlier. Every target value below is still a proposal.

Research date: 2026-11-18. This page is the summary. The evidence and citations are in six reports:

| Report | Question |
|---|---|
| [design-system-desktop-apps.md](design-system-desktop-apps.md) | What 16 real workbench apps use, read from their source |
| [design-system-desktop-rules.md](design-system-desktop-rules.md) | What macOS, Windows, GNOME, WCAG 2.2, Electron and Chromium require |
| [design-system-building-blocks.md](design-system-building-blocks.md) | Component libraries, tokens, chart colours, fonts and icons available today |
| [design-system-chatgpt.md](design-system-chatgpt.md) | How OpenAI builds the ChatGPT design system and what creates its clean look |
| [design-system-bot-apps-closed.md](design-system-bot-apps-closed.md) | What closed bot apps other than ChatGPT publish |
| [design-system-bot-apps.md](design-system-bot-apps.md) | What open-source bot apps and chat component kits use |

"[INFERENCE]" marks reasoning, not an observed fact. Counts in section 1 were measured on `dev` at commit `031e1504`.

## 0. Answer in one page

1. **The present system is a website system, and it is shared.** Default buttons and inputs are 40 px high, the default button is pill-shaped, and text size changes with window width. All 41 components of `ioe-digires` have a same-named file here and 27 are byte-identical (section 1).
2. **Workbench apps are smaller and flatter.** Of 11 apps that state a base size, 9 use 14 px or less. Where a control height is stated, five apps use 20 to 26 px. The two apps built like the present system (Goose and Jan) have 36 px buttons ([apps](design-system-desktop-apps.md) section 4).
3. **The operating systems add rules a website never meets:** the app draws its own title bar, menus belong to the operating system, and colours, contrast and accent should follow the system ([rules](design-system-desktop-rules.md) section 7).
4. **ChatGPT is clean because the scales are closed, not small.** OpenAI's published system has 735 token declarations, but resets Tailwind's defaults so every colour, size, radius and shadow comes from its own scales. It uses near-black primary actions, translucent borders and shadows only on floating layers ([ChatGPT](design-system-chatgpt.md) section 6).
5. **Three routes exist** (section 4). A: keep the component names and rebuild what is behind them. B: build a second library next to the old one and move screens over. C: adopt a ready-made dense kit.
6. **Recommended: route A.** 268 files import the components by name, so keeping the names leaves them almost unchanged. It matches ADR 0011 (change in place) and the AGENTS.md rule that all UI uses `@/components/ui`. It separates the two repos because the shared tokens and the 27 identical files are what get replaced.
7. **Route A fails if only colours change.** The size ladder, type scale, corner sizes and shapes must change too, or the result still looks like the IoE platform ([building blocks](design-system-building-blocks.md) section 8).
8. **First proof before committing:** restyle the five most-used components and view three screens (section 6).

## 1. What exists today (measured)

| Item | Value | How measured |
|---|---|---|
| Components in `frontend/components/ui` | 74, with 74 stories, 19,326 lines | file count, `wc -l` |
| Files outside it that import them | 268 | grep for `@/components/ui` imports |
| Distinct names imported | 157 | parsed import lists |
| Most imported | `Text` 167, `Button` 140, `Alert` 84, `Badge` 72, `Card` 67 files | same |
| Built on | Radix in 23 component files; class-variance-authority in 6; Tailwind CSS 4 | grep |
| Tokens | 434 custom properties in `app/globals.css`; 9 use `clamp()` | grep |
| Default control height | Button `h-10` (40 px), small 36, large 44; input the same | `button.tsx:30-33`, `input.tsx:207-210` |
| Default button shape | `rounded-full` (pill) | `button.tsx:30` |
| Body text | `--text-sm` 12 to 14 px and `--text-base` 13 to 15 px, by window width | `globals.css:127-128` |
| Corner sizes | 6, 8, 10, 14, 18, 22 px; cards use 18 px | `globals.css:101-106,110` |
| Fonts | Be Vietnam Pro (self-hosted), Geist Mono | `globals.css:3-15` |
| Decorative effect components | 19; 2 are used outside the design system (`fade-in`, `grain-overlay`) | name search in `app/`, `components/` |
| Default primary action | green `#0B6E3B` | `button.tsx:16-17`; `globals.css:260,296` |
| Borders | light: black at 10% default, 6% subtle; dark: graphite default, 16% subtle | `globals.css:279-280,471-472` |
| Card elevation | no shadow by default; `shadow` and `elevation` opt in to `shadow-float` | `card.tsx:56-60,79,102` |

Shared with the IoE platform (`ioe-digires/frontend`): 41 of its 41 component file names exist here; 27 are byte-identical; the font and corner-size tokens are the same; both are configured as shadcn projects.

What a change of tokens does and does not reach, in the 335 screen files (55,802 lines) outside `components/ui`:

| Item | Count | Follows a token change? |
|---|---|---|
| Corner classes such as `rounded-lg` | 277 in 113 files | yes |
| Design-system components given their own `className` | 653 in 171 files | no, each needs a look |
| Fixed heights `h-9`, `h-10`, `h-11` | 93 in 39 files | no |
| Hard-coded corner sizes | 20 in 7 files | no |
| Hard-coded hex colours | 86 in 4 files | no |
| Raw `<button>` | 4 in 3 files | no |

Not measured: how many of the 653 overrides change size or shape rather than spacing only.

## 2. What the evidence says

**Real apps** ([report](design-system-desktop-apps.md), 16 apps):

- Base text: 5 of 11 at 13 px or below (VS Code, Positron, JupyterLab, Insomnia at 13; GitHub Desktop at 12); 4 at 14 px; 2 at 16 px.
- Control or row height: VS Code 22, Zed 22, Blender 20, GitHub Desktop 25, Beekeeper 26 px. Grafana 32, Goose and Jan 36, Home Assistant 40 px.
- 6 use the operating system's font; 6 use Inter. 13 of 16 keep tokens as CSS custom properties.
- 6 build on a headless library, 6 write their own widgets. Only ComfyUI shows signs of a ready-made styled kit (PrimeVue, probable, not confirmed).
- 10 follow the operating system's light or dark setting. 7 confirm user themes.

**Operating-system rules** ([report](design-system-desktop-rules.md)):

- Default text: macOS 13 pt, minimum 10 pt. Windows 14 px, minimum 12 px regular. GNOME gives no number.
- Windows title bar 32 px. Window buttons are on the left on macOS and the right on Windows.
- WCAG 2.2: text contrast 4.5:1, component contrast 3:1, pointer target at least 24 by 24 px, and a non-drag way to do every drag action.
- CSS `AccentColor` is a fixed blue in Chromium, so the user's accent colour has to come from Electron.

**Building blocks** ([report](design-system-building-blocks.md)):

- Radix (in use) has no tree, table, combobox or splitter. Base UI has a combobox. React Aria Components has a tree, a table and long-list rendering.
- The shadcn tool now accepts Radix, Base UI or React Aria as its base.
- Dense kits with published sizes: Blueprint 20, 24, 30, 40 px buttons; Primer 24, 28, 32 px controls; Carbon has a condensed mode.
- Inter, Geist, IBM Plex Sans, Source Sans 3 and Roboto Flex cover Vietnamese in the files tested.
- Chart palettes designed for colour-blind readers give 8 colours (Okabe and Ito) up to 24 (Krzywinski).
- Of six icon sets, only Fluent System Icons and Codicons are drawn for 16 px. The app uses Lucide today.

**Bot apps** ([ChatGPT](design-system-chatgpt.md), [closed apps](design-system-bot-apps-closed.md), [open-source apps and kits](design-system-bot-apps.md)):

- OpenAI publishes three token tiers with 735 declarations. It resets Tailwind's colour, radius, shadow, type and weight scales so off-scale utility values are unavailable.
- Its default controls are 32 px; the ladder includes 22, 24, 26, 28 and 32 px. Shipped browser rows use 13 px interface text. Chat text stays larger.
- Primary actions are near-black. One accent is reserved for focus, links and state. Borders use three translucent strengths; shadows are limited to floating layers.
- The Apps SDK has 29 component folders but no table, tree, tab, sidebar or splitter. Its inline-card rules do not apply to workbench pages.
- Closed bot apps also keep chat prose one text step above chrome. Their documented approval modes default to asking first and grant access by scope.
- Of 17 open-source bot apps, 9 use the shadcn pattern (Radix plus Tailwind) that this app uses, and 14 use Tailwind. The stack is not what makes ChatGPT look different; the token values are.
- 9 of the 17 state a conversation column width: 750 to 928 px. In a side panel, Zed defaults to 640 px and LobeHub caps the conversation at 560 px.
- Agent parts recur across the 17 apps: reasoning block 13, tool-call card 13, approval or question prompt 12, context meter 12. Of 8 chat kits, 3 have a tool-call card and 3 an approval prompt.
- Several of these apps cannot be copied as code: Cherry Studio and Khoj are AGPL-3.0, Chatbox is GPL-3.0, and Open WebUI and LobeHub add their own terms. Ideas and numbers only.

The agent panel this app has today, for comparison (`frontend/components/agent`, 22 component files, 5,376 lines): drawer 440 px wide, 720 px expanded (`agent-drawer.tsx:224`); user message in a filled block up to 85% of the width with 22 px corners (`agent-transcript.tsx:305`, `--radius-2xl`); composer grows to 8 lines (`agent-composer.tsx:134`); cards for plan review, questions, file diffs, run progress and tool calls. It has a reasoning block, tool-call cards and approval prompts. A search for a context meter in `components/agent` and `lib/agent` found none.

## 3. Proposed target values

All of these are proposals for the owner to accept, change or reject.

| Item | Today | Proposed | Evidence |
|---|---|---|---|
| Base text | 12 to 14 px, changes with width | 13 px, fixed | 5 of 11 apps at 13 or below; macOS default 13 pt |
| Smallest text | 10 px (`--text-2xs`) | 12 px | Windows minimum 12 px regular |
| Control height | 36, 40, 44 px | 24, 28, 32 px; 28 default | Primer ladder; WCAG floor 24 px |
| Row height in lists and tables | not a token | 24 px compact, 28 px default | VS Code 22, GitHub Desktop 25, Beekeeper 26 |
| Corners | 6 to 22 px, pill buttons | 4 px controls, 6 px panels, no pills | GitHub Desktop 6; Grafana 4, 6, 10; JupyterLab 2 |
| Font | Be Vietnam Pro | operating system font, or Inter (decision 2) | 6 apps each; both cover Vietnamese |
| Agent transcript text | `text-sm`, 12 to 14 px by width, the same token as other body text (`text.tsx:50`, `agent-markdown.tsx:224`) | 14 px, one step above 13 px chrome | Grok, Gemini and Primer evidence in [closed apps](design-system-bot-apps-closed.md); ChatGPT shipped UI uses 13 px chrome and 16 px chat |
| Numbers | default figures | tabular figures in tables and charts | [rules](design-system-desktop-rules.md) section 5 |
| Tokens | one file with 434 custom properties | three tiers: raw values, roles, per-component; reset Tailwind's default scales | OpenAI, Primer, Fluent and Carbon publish this shape |
| Themes | light and dark | light, dark, follow the system, high contrast | 10 of 16 follow the system; forced-colours rule |
| Accent colour | green shared with IoE (`#0B6E3B`) | the green stays (owner, 2026-11-18, ADR 0015) | owner's decision |
| Primary actions | green | open: green as today, or neutral near-black with green kept for focus, selection, links and agent state | OpenAI components use neutral primary actions and semantic colour |
| Layout | web pages with a 240 px sidebar and a 52 px top bar (`globals.css:97-98`) | the owner's `desktop/` prototype (confirmed 2026-11-18, ADR 0015); regions and sizes in section 3.1. For the workbench page the owner then chose floating panels over one canvas (ADR 0015, decision 5) | owner's decision; issue #213 |
| Agent panel parts | 22 own component files | keep them; take missing parts (for example a context meter) from an open kit such as Vercel AI Elements (Apache-2.0) or assistant-ui (MIT) | [open-source apps and kits](design-system-bot-apps.md) section 3 |
| Chart series colours | not checked | at most 8 hues, then dash and marker | Okabe and Ito rule |
| Decorative effects | 19 components | remove the 17 unused; decide on the other 2 | section 1 |
| Elevation | cards have no shadow by default; 14 screen files use shadows | shadows only on floating layers | OpenAI uses drop shadows on menus, popovers, selects and tooltips |
| Title bar, menus | browser-style page | per-system title bar and native menus | [rules](design-system-desktop-rules.md) checklist rows 1 to 4 |

### 3.1 Layout reference: the earlier desktop prototype

The owner confirmed on 2026-11-18 that "the desktop app we design before" is the `desktop/` prototype (ADR 0008's `emswin` window). That folder is on the owner's machine and not in the repository, so its layout is written down here. Values were read on 2026-11-18 from `desktop/emswin/src/app/screens.rs:15-25` and `desktop/emswin/src/layout.rs:13-16`; they are the prototype's own units at 1x scale.

| Part | Size | Notes |
|---|---|---|
| Navigation sidebar | 220 px wide | workspace picker, pages, agent sessions, a "Needs your answer" dot |
| Top bar | 46 px high | |
| Status line | 26 px high | states of the local services |
| Environment tree dock (left) | 232 px wide | collapses to a 30 px rail; shortcut Option-1 |
| Inspector and Agent dock (right) | 352 px wide | two tabs; agent header 52 px; shortcut Option-2 |
| Analysis dock (bottom) | 200 px high | shortcut Option-3 |
| Toolbar | 44 px high | |
| Tab strip | 36 px high | |
| Button | 30 px high | |
| Text | 14 px on a 21 px line; list row 24 px | |
| Main area | the rest | agent chat or an open page; in the studio, the site canvas |

Other behaviour stated in the prototype's README: Command-period is focus mode; approval and question cards sit above the composer; nothing overlaps an open page.

Two points follow from these numbers. The prototype's own density (30 px buttons, 14 px text, 24 px rows) is already close to the workbench apps in section 2, and far from the present web system's 40 px controls. Its three docks match the three panes of issue #213 (list, canvas, inspector) plus an analysis dock.

## 4. Options

| | A. Same names, rebuilt behind | B. Second library, move screens over | C. Adopt a dense kit |
|---|---|---|---|
| What changes | Tokens, variants and internals of the 74 components; the 17 unused effects go | A new package; each screen switches its imports | The whole component and styling layer |
| What stays | Component names and props, Radix, Tailwind 4, Storybook, the 74 stories as a visual check | Old components until the last screen moves | React, ECharts, xyflow |
| Screen files touched | The 171 files with overrides and the 39 with fixed heights need a look; the rest follow the tokens | All 268, to change imports and props | All 268, plus Tailwind classes that the kit replaces |
| Separates from the IoE platform | Yes, once the 27 identical files and the shared tokens are replaced | Yes | Yes |
| Fits ADR 0011 (change in place) | Yes | Partly: two systems live side by side | No: a rebuild of the UI layer |
| Fits "all UI uses `@/components/ui`" | Yes | Needs the rule rewritten | Needs the rule rewritten |
| Missing parts (tree, table, splitter) | Added from another library when a screen needs them | Same | Kit may include them |
| Main risk | Looks too much like before if only colours change; a prop that means "pill" or "large" keeps its name with a new look | Two systems to maintain; mixed screens during the move | The kit's look and limits; at most 1 of the 16 surveyed apps does this |
| Effort | Not estimated | Not estimated | Not estimated |

**Recommended: A.** [INFERENCE] The names are the expensive part to change (268 files) and the look is the part the owner wants changed; route A changes the second without the first. Route B gives a cleaner break but costs a period with two systems, which ADR 0011 was chosen to avoid. Route C has at most one example among the surveyed apps.

The owner's direction of 2026-11-18 ("you do not have to build from scratch, you can reuse primitives like shadcn or whatever UI for Agents to save time") fits routes A and B, which both keep the shadcn pattern. It does not fit route C. Whether the 74 component names are kept (A) or a second library is built on the same primitives (B) is not stated.

A variant of A is to change the behaviour library too (Radix to Base UI or React Aria Components). The evidence does not require it now: the missing parts can be added one at a time.

## 5. Decisions needed from the owner

1. **Route:** A or B (see the note above). Work is planned on A unless the owner says otherwise.
2. **Font:** the operating system's font (looks native on each system, differs between them) or one bundled font such as Inter (looks the same everywhere).
3. ~~Accent colour~~: decided, the green stays (ADR 0015).
4. **Density:** the earlier prototype's values (14 px text, 30 px buttons, 24 px rows; section 3.1), or the values proposed above (13 px text, 28 px controls).
5. **Primary buttons:** green as today, or near-black with green kept for focus and selection.
6. **What happens in `ioe-digires`:** it keeps the present system unchanged, or the two repos stop sharing files in some other way. This page assumes it keeps it.
7. **What makes the result differ from the IoE platform**, now that the primitives and the green are the same: this page assumes sizes, type scale, corner sizes and layout.

## 6. First step if route A is chosen

Restyle `Text`, `Button`, `Alert`, `Badge` and `Card` with the proposed tokens on a branch, and look at three screens (a run list, the planning canvas and a results page) in the Electron window. At least one of these five names is imported by 216 of the 249 files that import design-system components by name (test and story files left out). The result shows how many of the 653 overrides break, which is the number no one has yet.

## 7. What this changes in existing documents

- [reuse-inventory.md](reuse-inventory.md) row I1 marks the design system "keep". Under routes A and B it becomes "adapt" or "rebuild".
- ADR 0011 was decided from that inventory. Route A stays inside it; routes B and C need it amended.
- [ui-stack.md](ui-stack.md) section 4 says to keep layout, theme and tokens in one place. That still holds for web and desktop builds of this app; it no longer extends to the IoE platform.

## Limits

- Nothing was built or rendered. No library was run inside Electron.
- The target values come from other apps and guidelines, not from tests with the lab's researchers.
- The six reports mark what they could not verify as "Insufficient data"; the largest gaps are GNOME sizes, Electron behaviour on Windows and Linux, and closed apps (Linear, Figma, Notion, Claude), which publish no sizes or could not be read.
- I re-checked a sample of the reports' figures at the source on the research date: six npm versions and licences, VS Code's 13 px base, GitHub Desktop's 12 px base and 25 px button, and Blueprint's button heights. The rest I did not re-check.
- No effort numbers are given because no source states one and no part has been tried.
