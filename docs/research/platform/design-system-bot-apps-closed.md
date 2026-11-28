# Design systems of closed AI chat and agent apps (not ChatGPT)

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18. Scope: Claude, Gemini, Microsoft Copilot, Perplexity, Grok, Mistral Le Chat, Cursor, GitHub Copilot Chat in VS Code, Notion AI, Raycast AI, Linear agents. Sources are first-party pages, vendor design systems, and CSS served to signed-out visitors. No account was created and no sign-in was used.

Not repeated here: the 16 open-source workbench apps in [design-system-desktop-apps.md](design-system-desktop-apps.md), the summary and target values in [design-system.md](design-system.md), and the component, token, font and icon options in [design-system-building-blocks.md](design-system-building-blocks.md). Section 3 of the first report already covers Linear (2024), Figma, Slack and Raycast themes. This note adds the AI apps and the agent patterns.

Marks used: "[INFERENCE]" is my reasoning. "[vendor]" is a claim a project makes about itself. "Insufficient data" means I looked and found no primary source. Keys such as [GEM1] point to "Sources".

## 0. Findings in one page

1. **Chat text is 14 to 16 px, not 12 to 13 px.** Grok's served CSS sets UI text 15 px, chrome 14, meta 13, line height 1.5 [S-GRK]. Gemini's roles are body-m 14 px and body-l 16 px [S-GEM]. Perplexity's body is 16 px [S-PPX]. Primer states 14 px as "Default body text size for UI" and 12 px as "Smallest text size for captions and compact UI elements" [GH2]. The 13 px workbench base in [design-system.md](design-system.md) fits chrome and tables. The agent transcript is a separate case (section 7, row 2).
2. **Tokens come in layers, and the layers are named by role.** Perplexity ships coloured primitives (`--odin-light-100`), then roles (`--bg-base`, `--fg-primary`), then parts (`--composer-*`, `--action-*`) [S-PPX]. Fluent says "Fluent uses two layers of tokens": global and alias [MS1]. Gemini ships 692 `--gem-sys-*` tokens beside 820 Material component tokens [S-GEM].
3. **A calm look is bought with few steps and few lines.** Linear's March 2026 refresh dims the sidebar, shrinks icons and cuts separators, under the rule "Structure should be felt not seen" [LIN3]. Radius ladders are short: Perplexity 10 tokens, Claude's marketing page 10, Cursor's marketing page 8 [S-PPX][S-CLD][S-CUR]. The owner's study of Grok Bot lists radii 2 to 18, a 4 px grid and control heights 20 to 32 [OWN1].
4. **One accent, chosen once.** Grok `#1084fe` [S-GRK], Perplexity teal `#016a71` [S-PPX], Claude marketing clay `#d97757` [S-CLD], Gemini primary `#0b57d0` with a dark pair `#a8c7fa` [S-GEM]. Microsoft says brand colour and "vibrant accents" mark AI moments and set them apart from the surrounding UI [MS5].
5. **Approval modes converge.** VS Code (Manual, Assisted, Allow all), Cursor (Auto-review, Allowlist, Run Everything) and Raycast (Ask, Auto, Always Allow) all use three levels, a default that asks, and scoped grants [VSC1][CUR3][RAY3].
6. **Agent output leaves the transcript.** Claude artifacts open "beside your conversation" [CLA2]. Gemini Canvas has its own panel [GEM1]. Copilot widgets have an inline mode and a side-by-side mode [MS4]. Grok Bot uses a pinned side panel for its computer [XAI1]. Microsoft caps inline widgets: no internal scrolling, tabs or filters, at most two primary actions [MS4].
7. **The same UI runs in a browser and in a desktop shell, and a root flag switches the difference.** Grok's served CSS has 58 matches for `data-desktop-ui` [S-GRK]. Perplexity's has `html:not(.todesktop)` rules [S-PPX]. Linear states that its Electron app also runs "in any browser" [LIN4].
8. **Closed vendors rarely publish values.** Of 11 products, 6 had a signed-out page I could read for CSS (Gemini, Copilot sign-in page, Grok, Perplexity, plus marketing pages for Claude and Cursor). Two returned a Cloudflare challenge (claude.ai, chat.mistral.ai) and I stopped there. Only 1 typeface licence is confirmed (Google Sans Flex, OFL-1.1).

## 1. Method and care

- **First-party text** was read on 2026-11-18 from the vendor's help centre, docs, blog or design site. Dates come from the page where it shows one.
- **Served CSS** was fetched with `curl` and a generic desktop Chrome User-Agent string, with no cookies and no sign-in. No browser was started. No script was run on any page. Nothing was cached to the repo.
- **Challenge pages are a stop sign.** `https://claude.ai/login` and `https://chat.mistral.ai/chat` returned HTTP 403 with the title "Just a moment..." (Cloudflare). I did not retry or work around either. Both are recorded as "Insufficient data: blocked".
- **Cap of 6 products.** Notion, Raycast, Linear and GitHub pages also loaded. I did not analyse their CSS.
- **Marketing pages are labelled.** Claude and Cursor values come from marketing pages, not from the app. The Copilot values come from the sign-in landing page, not from the chat.
- **Counts are ceilings.** Served CSS holds utility classes and some third-party code (for example KaTeX maths fonts). A count is an upper bound for one screen, and the products are not equal in how much they ship.

## 2. What each vendor says about itself

| Product | Design system or kit | Typeface and licence | Colour, density, motion, theming | Desktop shell | Source |
|---|---|---|---|---|---|
| Claude | Name: Insufficient data | App typeface: Insufficient data. Marketing page loads Anthropic Sans, Serif, Mono (section 3); licence Insufficient data | Colour mode: Light, Match System, Dark. Chat font: Default, Match System, Dyslexic Friendly. Artifacts open "beside your conversation". Claude Code desktop has three view modes (Verbose, Normal, Summary) and drag-and-drop panes | Insufficient data (no first-party statement of the shell) | [CLA1][CLA2][CLA3] |
| Gemini | Google calls the 2026 redesign "Neural Expressive", with "fluid animations, vibrant colors, new typography and haptic feedback" [vendor]. Material 3 Expressive research: 46 studies, more than 18,000 participants | Google Sans Flex, a variable font; Google says both fonts were open-sourced in 2025. Licence OFL-1.1 (GitHub API on the research date) | Theme "matches the color scheme of the device" by default. Canvas: Code view, console, "Select & ask", auto-save | Insufficient data | [GEM1][GEM2][GEM3][GEM4][GEM5][GEM6] |
| Microsoft Copilot | Fluent 2. For Microsoft 365 Copilot widgets the rule is "Use Copilot-aligned Fluent 2 components, spacing, typography, and tokens". For consumer copilot.com the link to Fluent is not stated [INFERENCE: likely] | Fluent's primary typeface is Segoe UI, and "the system defaults to native system fonts" on each platform. Segoe licence: Insufficient data | Two token layers (global, alias). AI moments use "product brand colors and vibrant accents". macOS app lists "Light and dark mode". Wait UX rules in section 5 | Insufficient data | [MS1][MS2][MS4][MS5][MS7] |
| Perplexity | Name: Insufficient data | Insufficient data (first party). Served CSS names the files "Curious Sans" and "Curious Serif" (section 3); licence Insufficient data | Preferences: Theme (Light, Dark, System), Answer font. The Comet launch post has no design values | Served CSS carries a `.todesktop` class (section 3) | [PPX1][PPX2] |
| Grok | Name: Insufficient data. The xAI post on Grok Bot describes decisions, not tokens | Insufficient data | Grok Bot design: avatar shows state, three levels of access to the bot's computer, inline cards in the transcript (section 5) | Insufficient data (first party) | [XAI1] |
| Mistral Le Chat | Insufficient data. Le Chat was renamed Vibe on 12 Aug 2026 (modes Vibe Work, Vibe Code); the URL chat.mistral.ai stays | Insufficient data | Insufficient data | Insufficient data | [MIS1] |
| Cursor | Cursor was a VS Code fork. Cursor 3 (2 Apr 2026) built a new interface "from scratch, centered around agents" and keeps the IDE one command away | CursorGothic and Berkeley Mono on the marketing page; licence Insufficient data | Colour theme (Cursor Dark, Default Dark and Light Modern), optional OS follow, font size and family as settings | VS Code based editor; Agents Window is new | [CUR6][CUR2][CUR7] |
| GitHub Copilot Chat in VS Code | The VS Code workbench and its `--vscode-*` theme variables ([VS7] in the first report). On github.com the design system is Primer, "The design system for GitHub"; that Copilot Chat uses it is not stated in a page I read [INFERENCE: likely] | VS Code: system stacks ([VS2] in the first report). Primer: Mona Sans VF first in its font stack, then system fonts; Mona Sans is OFL-1.1 | Settings `chat.fontFamily`, `chat.fontSize`, code font, sticky prompts, timestamps. View mode: Compact (default), Verbose, Conversation | Electron (first report) | [VSC3][GH1][GH2][GH4] |
| Notion AI | Insufficient data. Config 2026 talk "Everyone's still eating: building Notion's design system" exists; only its description was readable | Insufficient data | Notion says it sees AI "as a horizontal layer that works with every block" [vendor, 21 Sep 2023] | Insufficient data | [NOT1][NOT2] |
| Raycast AI | Insufficient data | Insufficient data | Themes (Pro): background, primary text and support colours, with separate Light and Dark themes and a Theme Studio. AI Chat opens in its own window; zoom with ⌘ - and ⌘ + | Insufficient data | [RAY1][RAY2] |
| Linear agents | Own system; themes from three inputs (base, accent, contrast) in LCH, replacing 98 per-theme variables [vendor] | Inter Display for headings, Inter elsewhere [vendor]; Inter is OFL-1.1 (GitHub API) | 12 Mar 2026 refresh: dimmer sidebar, compact tabs, fewer icons, fewer separators | Electron, "not just ... a native app but also ... any browser" [vendor] | [LIN3][LIN4] |

### 2.1 Vendor systems that matter for a chat surface

These are published systems. The link to each product is graded.

| System | Tokens that matter for chat | Values read | How sure is the link to the product |
|---|---|---|---|
| Fluent 2 (Microsoft) | Font sizes base100 to hero1000; line heights; radii; family stack [MS6] | Base 200 12/16, base 300 14/20, base 400 16/22, base 500 20/28 px; radii medium 4, large 6, xLarge 8, 2xLarge 12 px; weights 400, 500, 600, 700; base family starts `'Segoe UI'`, mono `Consolas` | Stated by Microsoft for Microsoft 365 Copilot widgets [MS4]. Consumer Copilot: not stated. The repo licence field reads NOASSERTION on the API |
| Material 3 (Google) | Type roles (display, headline, title, body, label), shape corners, motion durations | Read from Gemini's served CSS, section 3: shape xs 4, m 12, l 16, xl 28 px; durations 100, 300, 500 ms | High: the served tokens use M3 role names. Google also names its own layer `--gem-sys-*` [S-GEM] |
| Primer (GitHub) | Control sizes, text sizes, radii, stacks [GH2] | Controls xsmall 24, small 28, medium 32, large 40 px; text xs 12, sm 14, md 16 px; radii 3, 6, 12 px and full; package `@primer/primitives` 11.10.0, MIT, API date 2026-11-18 | github.com: Primer is "The design system for GitHub" [GH1]. Copilot Chat on github.com: not stated. VS Code: not Primer |
| VS Code (Microsoft) | Workbench colour ids, chat settings | See the first report; chat adds `chat.fontSize`, `chat.editor.*` [VSC3] | Stated: Copilot Chat is a VS Code view; the VS Code UX guidelines overview does not list a chat container [VSC6] |

## 3. Served CSS, signed-out pages (2026-11-18)

Every row is an unauthenticated `curl` of the URL shown. Page types: **app** = the signed-out app shell; **sign-in** = a landing page with a sign-in button; **marketing** = a product page, not the app.

### 3.1 Pages, tokens and fonts

| Product | URL and CSS files | Page type | Distinct custom properties and naming | Font stack | Base size |
|---|---|---|---|---|---|
| Gemini | `https://gemini.google.com/app`; `gstatic.com/.../islands-CFOQPaqh.css` plus 5 inline blocks | app (signed-out) | 2000. `--mat-*` 820 (button 130, form 86, ...), `--gem-sys-*` 692 (typography 504, colour 131, motion 26, shape 18, spacing 7, state 6), `--bard-*` 209 | `Google Sans Flex, Google Sans, Helvetica Neue, sans-serif`; also `Google Sans Code` | `body` sets no size. Roles: body-s 12, body-m 14, body-l 16, body-xl 18; label-s 11; title-l 22; headline-s 24; display-l 57 px. A `body-l-dense` role exists |
| Microsoft Copilot | `https://copilot.com/` (from copilot.microsoft.com); 3 files on `res.cdn.office.net` (`unauth-*.css`, `sharedfontstyles-*.css`) | sign-in (title "Microsoft Copilot \| Sign in") | 195, of which 64 are icon or logo image names; `--cc-*`, `--uhf-*`. No token scheme visible | `SegoeUI, Helvetica, Arial, sans-serif`; `SegoeSans` in `@font-face` | `body` sets no size. Body colour `rgba(255,255,255,.87)` on `#1F1F1F` |
| Grok | `https://grok.com/`; 5 files on `cdn.grok.com/_next/static/chunks/` | app (signed-out) | 935. `--grok-*` 329 (`bg` 40, `palette` 38, `font` 27, `icon` 26, `space` 15, `radius` 14, `border` 13, `text` 13), Tailwind `--tw-*` 136 | `universalSans` then Inter, `ui-sans-serif, system-ui`; mono IBM Plex Mono, Geist Mono | `:root` `--font-size-ui` 15, `chrome` 14, `meta` 13, `label` 15, `title` 16 px; line height 1.5 |
| Perplexity | `https://www.perplexity.ai/`; `.../_spa/assets/style__v2-DB5gJp1g.css` (HTML shell 20 KB) | app (signed-out) | 824, in three tiers: primitives per colour family (`--odin-light-100`, `--shiva-dark-400`, about 20 steps each), roles (`--bg-base`, `--fg-primary`, `--border-base`, `--surface-raised`, `--layer-subtle`), parts (`--accent-*` 19, `--action-*` 41, `--composer-*` 9, `--ui-heading-*`, `--multiagent-*` 8) | `pplxSans` (file `Curious-Sans-1.002-VF.woff2`, weights 300 to 900), `pplxSerif`, `pplxSansMono`, `berkeleyMono`, `fkGroteskNeue` | `body` 16 px. Headings: section 16, title 20, headline 28, display 36, hero 46 px |
| Claude | `https://claude.com/product/overview` (from www.anthropic.com/claude); 8 files under `/_next/static/chunks/` | **marketing, not the app** | 307. `--color-gray-050..950`, `--theme-background-primary`, `--br-*` 10, `--sp-*` 17, `--body-1..3`, `--headline-1..5`, `--line-height-*` 7 (1 to 1.7), `--text-width-body` 60ch | `anthropicSans`, `anthropicSerif`, `anthropicMono`, self-hosted, fallbacks `system-ui`, Georgia, `ui-monospace` | `body` is `--body-3` = 15 px; `--body-2` 17 px; `--body-1` 19 to 20 px |
| Cursor | `https://cursor.com/`; 4 files under `/marketing-static/_next/static/` | **marketing, not the app** | 518. `--color-*` 106 incl. `--color-theme-*` (bg, card, border-01..03, button-*, accent), Tailwind-style `--text-*`, `--radius-*`, `--spacing`; `--leading-product-base` 1.33333 | `CursorGothic` (400, 700 self-hosted), `cursorDisplay`; mono `berkeleyMono` then `ui-monospace`; serif EB Garamond | Insufficient data (not stated at `body`) |
| Claude app | `https://claude.ai/login` | Cloudflare challenge, HTTP 403 | Insufficient data: blocked | Insufficient data: blocked | Insufficient data: blocked |
| Mistral Le Chat | `https://chat.mistral.ai/chat` | Cloudflare challenge, HTTP 403 | Insufficient data: blocked | Insufficient data: blocked | Insufficient data: blocked |

### 3.2 Counts

Method: distinct normalised literals in the whole served CSS. Colours: hex, `rgb()`, `hsl()`, `oklch()`, `lab()`, `color()`. Font sizes and radii: single literal `px`, `rem` or `em` values at 16 px per rem. Shadows: distinct `box-shadow` strings.

| Product | Colours | Font sizes | Radii | Shadows | Accent, theme and shell facts in the same CSS |
|---|---|---|---|---|---|
| Gemini | 571 | 93 | 11 | 54 | Shape tokens xs 4, m 12, l 16, xl 28 px, full 9999; spacing 4 to 28 px in 4 px steps; motion short2 100, medium2 300, long2 500 ms. Primary `#0b57d0` and `#a8c7fa`, surface `#fff` and `#131314` (which is light and which is dark is [INFERENCE]). 121 matches for `.dark` or `data-theme` |
| Microsoft Copilot | 114 | 25 | 17 | 17 | No `.dark` or `data-theme` rules; one `prefers-color-scheme` rule |
| Grok | 486 | 67 | 32 | 40 | Accent `#1084fe`. `--grok-radius-sm` 6, `md` 8, `lg` 12 px. `--grok-space-2` 8, `3` 12, `4` 16. 678 matches for `.dark`. 58 matches for `data-desktop-ui`. `theme-color` `#f9f8f7` light, `#1e1f22` dark. Weights such as 425, 550, 650 |
| Perplexity | 460 | 99 | 22 | 20 | Radius tokens 2, 4, 6, 8, 10, 12, 16, 20, 24 px and full. Accent `--shiva-light-600` `#016a71`. Page background `#fcfcf9` light, `#100e12` dark. Theme by `data-color-scheme` (369 uses) plus `prefers-color-scheme` (17). Weights such as 350, 450, 550, 650. `.todesktop` rules |
| Claude (marketing) | 93 | 32 | 24 | 43 | `--color-clay` `#d97757`; neutrals `#faf9f5` (gray-050) to `#141413` (gray-950). `--br-*` 2, 4, 6, 12, 16, 24, 32, 48, 64 px. Borders 0.5, 1, 1.5, 2 px. Weights 480, 500 |
| Cursor (marketing) | 381 | 102 | 26 | 25 | `--color-accent` follows `--color-theme-accent`, with 10 % and 25 % `color-mix()` tints. `--radius-xs` 4, `md` 8, `2xl` 16 px. `theme-color` `#f7f7f4`, `#14120b`. `data-theme="dark"` |

[INFERENCE] `.todesktop` points to the ToDesktop service, which wraps web apps as Electron apps. The CSS alone does not prove the shell.

## 4. The owner's local study (not a primary source)

Background only. These are notes the owner keeps outside this repo. I read three files and changed nothing.

| Topic | What the note says | File and heading |
|---|---|---|
| Grok Bot tokens | Built at run time from light and dark primitives into roles: `pane`, `chrome`, `sidebar`, `elevated`, `base`, `accent`, `danger`, `success`, `warn`. `data-theme` is `cursor-light` or `cursor-dark`; dark mode recomputes tokens | `grok-bot-study.md`, "Design tokens" |
| Grok Bot values | Light accent `#1680f3`; status danger `#e72e3b`, success `#10ab61`, warn `#da830e`; text alpha 68, 56, 40 %; type 11, 12, 13, 14, 15, 17, 22, 26 px with body 14/20; radii 2, 4, 6, 8, 12, 14, 16, 18, chat bubble 18; 4 px grid; control heights 20, 24, 28, 32; z layers 3000, 4000, 100000 | same |
| Grok Bot type | A gated variable typeface, XVF, "raises the radii by 2 px across the board" | same |
| Grok Bot motion | Default spring stiffness 1000, damping 63; tweens 0.3 s and 0.1 s; duration tokens 50, 100, 150, 200, 300 ms; press scale 0.98; reduced motion honoured in four places | `grok-bot-study.md`, "Motion" |
| Grok Bot layout | Sidebar 280 px (240 to 400, collapses to 88), info pane 320 px; focus rings only after keyboard use | `grok-bot-study.md`, "4. Window layout" |
| Grok Bot stack | StyleX, Base UI, Motion; settings has General (appearance, languages) | `grok-bot-study.md`, "Stack", "Screens" |
| Who made it | The study names `com.anysphere.sand`. The xAI post (section 5) presents Grok Bot as xAI's product. I do not resolve this | `grok-bot-study.md`, opening; [XAI1] |
| Appearance settings the owner planned for their own rebuild | Theme System, Light, Dark; accent (theme's own, system, hex); material Glass, Clear, Solid; density Compact or Islands; interface font and size 11 to 20 px (default 14); chat style Reader (bubbles), Spine, Console; fold tool runs; expand thoughts; reduce motion | `settings-appearance-blueprint.md`, "3. Appearance page" |
| Hover preview of themes | Hovering a theme previews it on the whole window; clicking keeps it | `settings-appearance-blueprint.md`, "1. What the user will see" |
| Tern vs Grok Bot | No design-system, token, type, colour or density content found by keyword search | `tern-vs-grok.md` |

The blueprint describes the owner's own app, not a closed product. It is an option list, not evidence about Grok Bot.

## 5. Agent interface patterns the vendors document

| Area | Documented rule | Product and link |
|---|---|---|
| Identity | "An agent should always disclose that it's an agent", marked with a badge in user lists | Linear [LIN1] |
| Native actions | Agents "should be able to work through existing UI patterns and standard actions of the platform" | Linear [LIN1] |
| Delegation | Assigning an issue sets the agent as `delegate`, "so humans maintain ownership while agents act on their behalf" | Linear [LIN2] |
| Feedback and state | Instant but "unobtrusive" feedback on invocation; show thinking, waiting for input, executing, finished; inspect reasoning and tool calls | Linear [LIN1] |
| Wait feedback | No animation for waits under 1 s; spinners under about 3 s with an "-ing" label; determinate progress bar for longer waits; one indicator, not many | Microsoft Fluent [MS3] |
| Approvals | Permission levels Manual (default), Assisted, Allow all. "Allow Once is the default action"; scopes: command prefix, host, file or folder; this session or always. Levels blocked by policy "remain visible but disabled". Sandbox applies even under Allow all | VS Code [VSC1] |
| Approval message | Extension tools always get a confirmation; `prepareInvocation` may give a custom message "with enough context to understand what the tool is doing" | VS Code [VSC4] |
| Run modes | Auto-review ("the safest useful setup for most people"), Allowlist, Run Everything. A classifier reviews calls that cannot run in the sandbox | Cursor [CUR3] |
| Tool permissions | Ask, Auto (default on paid plans), Always Allow; per-chat override; pending confirmations pause the run | Raycast [RAY2][RAY3] |
| Plans | Plan Mode: clarifying questions, research, a reviewable plan you edit in chat or markdown, then "click to build" | Cursor [CUR4] |
| Queue and steer | Enter queues a message; Cmd+Enter sends now; "Send now" delivers at the next tool call; queued messages can be reordered; Stop does not undo edits | Cursor [CUR1]; VS Code [VSC3] |
| Diffs and review | Working set with Keep and Undo per change, file or all; a "changed-files pill" with diff statistics; diff view Inline, Side by Side or Automatic (switches to inline when narrow); checkpoints restore files and chat | VS Code [VSC2]; Cursor checkpoints [CUR1] |
| Review agent | Agent Review runs after a commit, by `/agent-review`, or from Source Control; depth Quick or Deep | Cursor [CUR5] |
| Background and multi-agent | Sidebar lists every active and recent session, filterable by status, project, environment; sessions archive when the PR merges. Agents Window runs parallel local and cloud agents, with worktrees | Claude Code desktop [CLA3]; Cursor [CUR2] |
| Side chats | Side chat reads the main thread but "don't add anything back" (Claude); durable side chat with its own transcript (Cursor) | Claude [CLA3]; Cursor [CUR1] |
| Transcript detail | View modes Compact, Verbose, Conversation (VS Code); Verbose, Normal, Summary (Claude Code desktop) | VS Code [VSC3]; Claude [CLA3] |
| Work products | Artifacts open beside the chat, edit by talking or directly, template types Docs, Slides, Sheets, Whiteboards; Canvas has Code, console, "Select & ask" | Claude [CLA2]; Gemini [GEM1] |
| Inline widgets | "Inline is not a mini-application." No internal scrolling, pagination, tabs, filters. At most two primary actions. Expanding collapses the inline widget to a "chiclet card" | Microsoft 365 Copilot [MS4] |
| Persistent agents | Avatar carries state (idle, thinking, working, waiting, blocked, done); hover shows the current action. Computer in three levels: status icon, pinned side panel preview, full-screen takeover. Inline cards in the transcript. Floating, modal and full-screen variants were tried and dropped | Grok Bot, xAI [XAI1] |
| High-stakes actions | The agent "ask[s] you first before performing high-stakes actions like spending money or sending emails" | Gemini Spark [GEM3] |

## 6. Comparison table

Evidence grades: **first-party** = statement in vendor docs or posts; **CSS** = served signed-out CSS (marketing or sign-in pages marked); **owner's study** = section 4; **none** = no source found.

| Product | Design system or kit | Typeface | Base size | Accent | Message style | Appearance settings | Evidence grade and link |
|---|---|---|---|---|---|---|---|
| Claude | Insufficient data (name). Marketing tokens `--theme-*`, `--color-gray-*` | Anthropic Sans, Serif, Mono (marketing page); licence Insufficient data | App: Insufficient data. Marketing body 15 px | One accent: clay `#d97757` (marketing) | Insufficient data (app blocked) | Colour mode, chat font | first-party [CLA1]; CSS marketing [S-CLD] |
| Gemini | Material 3 based tokens; "Neural Expressive" | Google Sans Flex (OFL-1.1), Google Sans, Google Sans Code | No body size; body-m 14, body-l 16 px | One primary token, plus avatar gradient tokens `--bard-color-*gradient*` [INFERENCE: brand gradient] | Insufficient data | Theme: light, dark, follows device | first-party [GEM2][GEM3]; CSS app [S-GEM] |
| Microsoft Copilot | Fluent 2 (stated for M365 Copilot; consumer not stated) | Segoe UI, Segoe Sans | Fluent v9 base 14/20 px; page: not set | Brand colours for AI moments | Insufficient data | Light and dark (macOS app) | first-party [MS1][MS4][MS7]; CSS sign-in [S-COP] |
| Perplexity | Own, three tiers, no name | `pplxSans` (Curious Sans), serif, mono; licence Insufficient data | 16 px | One accent: teal `#016a71` | Insufficient data | Theme, answer font | CSS app [S-PPX]; first-party [PPX1] |
| Grok (grok.com) | Own `--grok-*` plus Tailwind | `universalSans`, Inter, IBM Plex Mono, Geist Mono; licence Insufficient data | 15 px UI, 14 chrome, 13 meta | One accent: `#1084fe` | Insufficient data | Insufficient data | CSS app [S-GRK] |
| Grok Bot (desktop) | Own; StyleX and Base UI per owner's study | Gated variable face "XVF" (owner's study); xAI: Insufficient data | 14/20 (owner's study) | One accent `#1680f3` (owner's study); purple status icon (xAI) | Bubbles, radius 18 (owner's study); inline cards (xAI) | Appearance under General; contents not listed | first-party [XAI1]; owner's study [OWN1] |
| Mistral Le Chat (Vibe) | Insufficient data | Insufficient data | Insufficient data | Insufficient data | Insufficient data | Insufficient data | none; blocked; rename only [MIS1] |
| Cursor | VS Code workbench; new Agents Window | CursorGothic, Berkeley Mono (marketing) | Insufficient data | One accent via `--color-theme-accent` (marketing) | Insufficient data | Colour theme, OS follow, font size and family | first-party [CUR6][CUR7]; CSS marketing [S-CUR] |
| GitHub Copilot Chat in VS Code | VS Code tokens; Primer on github.com (link inferred) | VS Code system stacks; Primer Mona Sans VF (OFL-1.1) | VS Code 13 px (first report); Primer 14 px | Follows editor theme | Insufficient data | Chat font and size, code font, view mode | first-party [VSC3][GH2] |
| Notion AI | Insufficient data | Insufficient data | Insufficient data | Insufficient data | Insufficient data | Insufficient data | first-party, design principle only [NOT1] |
| Raycast AI | Insufficient data | Insufficient data | Insufficient data (zoom setting only) | User theme colours | Insufficient data | Themes, light and dark pair, chat zoom | first-party [RAY1][RAY2] |
| Linear agents | Own; three-input LCH themes | Inter Display, Inter (OFL-1.1) | Insufficient data | User-chosen accent input | Agent session and comments in the issue feed | Base, accent, contrast; light, dark | first-party [LIN1][LIN3][LIN4] |

## 7. What to copy

| # | Lesson | Evidence and grade | How it applies to a dense workbench with an agent panel |
|---|---|---|---|
| 1 | Three token tiers named by role: primitives, roles, parts | Perplexity `--odin-*` to `--bg-base` to `--composer-*` (CSS); Fluent global and alias [MS1] (first-party) | Keep raw palette steps private. Components read roles (`bg-base`, `fg-secondary`, `border-subtle`). Add part tokens only where a part differs, for example `composer-*`, `run-status-*` |
| 2 | Chat text is one step larger than chrome | Grok 15 UI, 14 chrome, 13 meta (CSS); Gemini body-m 14 (CSS); Primer 14 default, 12 smallest (first-party) | [INFERENCE] 13 px for tables, trees and chrome; 14 px for the agent transcript; 12 px floor. Line height 1.5 for prose, 1.33 for dense rows (Cursor `--leading-product-base`, CSS) |
| 3 | One accent, neutral chrome, a separate series palette for charts | Four accents above (CSS); Microsoft limits vibrant accents to AI moments [MS5] (first-party) | One accent for primary action, selection and agent activity. Chart colours stay in a separate palette so a chart never reads as "the agent" |
| 4 | Remove lines and dim the frame before adding decoration | Linear: "Structure should be felt not seen"; dimmer sidebar, fewer separators, smaller icons [LIN3] (first-party) | Review each border: keep those that split panes. Make the sidebar one neutral step below the canvas. Set icons 16 px in rows. Count separators before and after |
| 5 | Short radius and weight ladders | Radius tokens: Perplexity 10, Claude 10, Cursor 8 (CSS); fractional weights 350, 425, 450, 480, 550, 650 on variable fonts (CSS) | A ladder of 4 radii, 3 weights. Use a variable font if the licence allows (Google Sans Flex, Mona Sans and Inter are OFL-1.1) |
| 6 | Theme from few inputs; offer few appearance settings | Linear 98 variables to 3 inputs [LIN4] (first-party); Raycast background, text, support colours [RAY1]; Claude two settings [CLA1] | Ship System, Light, Dark, plus accent and zoom. Derive the rest. The owner's blueprint adds density and a chat style (owner's study) |
| 7 | Approval in three modes, with scoped grants | VS Code, Cursor, Raycast (first-party) | Agent panel: Ask, Auto-review, Allow all. Default Ask. Scopes: this call, this session, this project. Show policy-blocked modes disabled, not hidden |
| 8 | Cheap, honest status | Fluent Wait UX [MS3]; Linear AIG states [LIN1]; xAI avatar state [XAI1] (first-party) | One status chip per run: thinking, waiting for you, running, done, failed. A determinate bar with a label for simulations. No animation under 1 s. One indicator at a time |
| 9 | Results in a side panel; inline cards stay small | Claude, Gemini, Copilot, Grok Bot (first-party) | Charts and tables open in a pinned panel beside the agent. Inline cards: a summary, at most two actions, no inner scroll [MS4] |
| 10 | Review changes with Keep and Undo, and a checkpoint | VS Code working set [VSC2]; Cursor checkpoints [CUR1] (first-party) | When the agent edits the canvas or a run configuration, list the changes with Keep and Undo per item and keep a restore point [INFERENCE] |
| 11 | Transcript detail levels | Compact, Verbose, Conversation [VSC3]; Verbose, Normal, Summary [CLA3] (first-party) | Default to a compact transcript that folds tool calls under one line. Verbose on request |
| 12 | One UI, a root flag for the desktop shell | `data-desktop-ui` 58 matches (CSS); `.todesktop` (CSS); Linear browser and Electron [LIN4] (first-party) | One attribute on `html` hides browser-only controls and shows window controls. Needed because the app runs in Electron and in a browser |
| 13 | Short, named motion tokens and a reduce-motion path | Gemini 100, 300, 500 ms (CSS); owner's study 50 to 300 ms, springs, four reduce-motion hooks | Durations 100 and 200 ms; no spring on data views; honour the system reduce-motion setting |

## Limits of this study

- **Signed-out only.** I read no signed-in value. For Claude and Mistral the app pages were blocked. The Claude and Cursor values are from marketing pages and may not match the app. The Copilot values are from a sign-in page and say little about the chat.
- **Message style is mostly Insufficient data.** Class names in the served CSS did not name bubble or plain styles, and no first-party page states it.
- **Type licences.** Only Google Sans Flex, Mona Sans and Inter were checked against a repository licence field (all OFL-1.1). Segoe, Anthropic Sans, Curious, CursorGothic and universalSans: Insufficient data.
- **Counts are ceilings and not comparable one to one.** A marketing page ships less CSS than an app. Counts include utility classes and third-party code.
- **Pairs of colour values** (Gemini primary and surface) rest on declaration order: [INFERENCE] that the first is light.
- **Not read:** Notion and Raycast shipped CSS, Linear CSS, Perplexity's own design write-ups, the Notion Config talk itself, Mistral design pages, and any first-party statement of the Claude, Gemini, Copilot, Perplexity, Notion and Raycast desktop shells.
- **Dates.** Docs change often. Pages carry their own dates where shown. Microsoft's "Meet Copilot" post is dated 2023-07-17, modified 2024-11-12, and the Notion AI post 2023-09-21.
- **Nothing was built or rendered.** No screenshot was taken, so "looks clean" is described only by the measurable parts above.

## Sources

Served CSS. All fetched 2026-11-18, signed out, by `curl`.

- [S-GEM] https://gemini.google.com/app and https://www.gstatic.com/bg3/boq-bard-web/islands/assets/islands-CFOQPaqh.css
- [S-COP] https://copilot.com/ and `https://res.cdn.office.net/officehub/bundles/` `unauth-eb70fa2b07.css`, `sharedfontstyles-64054f9286.css`, `unauth-copilotcom-164a413b4f.css`
- [S-GRK] https://grok.com/ and 5 files under https://cdn.grok.com/_next/static/chunks/
- [S-PPX] https://www.perplexity.ai/ and https://pplx-next-static-public.perplexity.ai/_spa/assets/style__v2-DB5gJp1g.css
- [S-CLD] https://claude.com/product/overview (marketing) and 8 files under /_next/static/chunks/
- [S-CUR] https://cursor.com/ (marketing) and 4 files under /marketing-static/_next/static/
- Blocked: https://claude.ai/login and https://chat.mistral.ai/chat (HTTP 403, Cloudflare "Just a moment...").

First-party pages.

- [CLA1] https://support.claude.com/en/articles/8887527-customizing-your-appearance-settings
- [CLA2] https://support.claude.com/en/articles/17153992-what-are-artifacts-and-how-do-i-use-them
- [CLA3] https://www.claude.com/blog/claude-code-desktop-redesign
- [GEM1] https://support.google.com/gemini/answer/16047321
- [GEM2] https://support.google.com/gemini/answer/13542227
- [GEM3] https://blog.google/innovation-and-ai/products/gemini-app/next-evolution-gemini-app (19 May 2026)
- [GEM4] https://design.google/library/google-sans-flex-font
- [GEM5] https://fonts.google.com/specimen/Google+Sans+Flex/license and `gh api repos/googlefonts/googlesans-flex` (OFL-1.1, 2026-11-18)
- [GEM6] https://design.google/library/expressive-material-design-google-research
- [MS1] https://fluent2.microsoft.design/design-tokens
- [MS2] https://fluent2.microsoft.design/typography
- [MS3] https://fluent2.microsoft.design/wait-ux/
- [MS4] https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/declarative-agent-ui-widgets-guidelines (ms.date 2026-06-18)
- [MS5] https://microsoft.design/articles/behind-the-design-meet-copilot/
- [MS6] https://github.com/microsoft/fluentui `packages/tokens/src/global/fonts.ts` and `borderRadius.ts`
- [MS7] https://support.microsoft.com/en-us/microsoft-365-copilot/getting-started-with-copilot-on-macos
- [PPX1] https://www.perplexity.ai/help-center/en/articles/10352993-account-settings
- [PPX2] https://www.perplexity.ai/hub/blog/introducing-comet (9 Jul 2025)
- [XAI1] https://x.ai/news/designing-grok-bot (3 Sep 2026)
- [MIS1] https://help.mistral.ai/en/articles/682992-le-chat-is-now-vibe (12 Aug 2026)
- [CUR1] https://cursor.com/docs/agent/overview
- [CUR2] https://cursor.com/docs/agent/agents-window
- [CUR3] https://cursor.com/docs/agent/security/run-modes
- [CUR4] https://cursor.com/docs/agent/planning
- [CUR5] https://cursor.com/docs/agent/agent-review
- [CUR6] https://cursor.com/blog/cursor-3 (2 Apr 2026)
- [CUR7] https://cursor.com/docs/configuration/themes
- [VSC1] https://code.visualstudio.com/docs/agents/run/approvals
- [VSC2] https://code.visualstudio.com/docs/agents/run/review-code-edits
- [VSC3] https://code.visualstudio.com/docs/copilot/chat/chat-agent-mode (page text covers chat sessions, queue, view modes, personalise chat)
- [VSC4] https://code.visualstudio.com/api/extension-guides/ai/tools
- [VSC6] https://code.visualstudio.com/api/ux-guidelines/overview
- [GH1] https://primer.style/
- [GH2] https://github.com/primer/primitives `src/tokens/functional/size/size.json5`, `src/tokens/base/typography/typography.json5`, `src/tokens/functional/size/radius.json5`, `src/tokens/functional/typography/font-stack.json5`; `package.json` 11.10.0; MIT (API 2026-11-18)
- [GH4] `gh api repos/github/mona-sans` (OFL-1.1); `gh api repos/rsms/inter` (OFL-1.1)
- [NOT1] https://www.notion.com/blog/the-design-thinking-behind-notion-ai (21 Sep 2023)
- [NOT2] https://www.youtube.com/watch?v=u7_Qof3AJ1g (Config 2026 talk; page description only)
- [RAY1] https://manual.raycast.com/themes
- [RAY2] https://manual.raycast.com/ai/ai-chat
- [RAY3] https://manual.raycast.com/ai/ai-extensions
- [LIN1] https://linear.app/developers/aig
- [LIN2] https://linear.app/developers/agents
- [LIN3] https://linear.app/now/behind-the-latest-design-refresh (12 Mar 2026)
- [LIN4] https://linear.app/now/how-we-redesigned-the-linear-ui

Owner's local study (not a primary source; outside this repo).

- [OWN1] own notes, not public: `app-rev/reports/grok-bot-study.md`
- [OWN2] own notes, not public: `app-rev/reports/settings-appearance-blueprint.md`
- [OWN3] own notes, not public: `app-rev/reports/tern-vs-grok.md`
