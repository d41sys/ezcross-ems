# How OpenAI builds the ChatGPT design system (2026-11-18)

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18. Scope: what OpenAI publishes and ships for the ChatGPT look, and which parts a dense workbench with an agent panel could copy. Not repeated here: the 16 workbench apps ([design-system-desktop-apps.md](design-system-desktop-apps.md); Goose and Jan are rows there), the operating-system rules, and the component libraries ([design-system-building-blocks.md](design-system-building-blocks.md)). "ezcross today" and "proposed" values come from [design-system.md](design-system.md) sections 1 and 3. "[INFERENCE]" marks my own reasoning. "[vendor]" marks a project's claim about itself. Numbers I computed (counts, contrast ratios) say so and name their table. Sources S1 to S17 are listed at the end.

## 0. Findings in one page

1. **The look comes from a small closed token set, not from few tokens.** `openai/apps-sdk-ui` has three token tiers (primitive, semantic, component), 735 custom-property declarations, and wipes Tailwind's default colour, radius, shadow and weight scales so only its own steps exist (T1). The count is high. The visible palette is small: one pure grey ramp of 25 steps, 7 hue ramps, and 3 border strengths.
2. **The shipped chatgpt.com stylesheet uses the same token names and values.** Examples: `--gray-500` is `#5d5d5d`, `--green-500` is `#00a240`, radius base steps 2 to 24 px, `--shadow-hairline` (T9). The web app, the Codex desktop UI and the SDK share one palette and token vocabulary.
3. **Colour is for status, focus and links. Primary actions are near-black.** The SDK "primary" button is `#181818` on white and inverted in dark. Blue appears as the focus ring, links and "info". Red, orange, yellow, green and purple are status roles (T3, M3, M4).
4. **Separation is by alpha borders and tint, not by shadow.** Borders are ink at 5, 10 and 15 per cent in light (6, 12, 20 in dark), drawn at 1 px, or 0.5 px on screens at 1.5x or more. Drop shadows appear only on four floating layers: Menu, Popover, Select, Tooltip (T3, T6, M6).
5. **Type is plain.** Letter spacing is 0 on all 15 steps, text weight 400, headings 600, buttons 500. The system font stack is the default. OpenAI Sans is opt-in by a utility class, and the Apps SDK rules say "Don't use custom fonts" (T4, S10, S16).
6. **The control ladder already reaches workbench density.** Nine heights from 22 to 48 px in steps of 2 to 4 px; default 32. Radius follows size: 6, 8, 10, 12 px. Shipped UI rows are 36 px with 13 px text in the browser build (T5, T9).
7. **"Clean" is not a property of the whole shipped stylesheet.** The served CSS defines 613 hex values outside theme presets, 38 literal pixel font sizes, 146 distinct `border-radius` values and 88 `box-shadow` values (T10). The clean look is the token layer plus restraint on the main chat surface. [INFERENCE] I did not measure which values the signed-out page renders.
8. **The SDK is a chat-card kit, not a workbench kit.** It has 29 component folders and no table, tab, tree, dialog, sidebar, splitter or toast. Its guidelines forbid tabs, nested scrolling and more than two actions inside an inline card (T8, S10). Copy the token and density rules. Do not copy the layout rules.

## 1. The published design system: `openai/apps-sdk-ui`

### 1.1 Repository facts (GitHub API, 2026-11-18)

| Item | Value | Source |
|---|---|---|
| Repo | `openai/apps-sdk-ui`, homepage `https://openai.github.io/apps-sdk-ui/` | S1 |
| Licence, stars, last push | MIT; 1,074 stars; pushed 2026-05-20T00:30:48Z | S1 |
| Version | `@openai/apps-sdk-ui` 0.2.2, published 2026-05-05 (tags v0.2.0, v0.2.1, v0.2.2) | S1, S2 |
| Description [vendor] | "Design system for building apps for ChatGPT with Apps SDK" | S2 |
| Primitive library | `radix-ui` ^1.1.3 | S2 |
| Tailwind | peer `^4.0.10`; built with 4.0.17 (`@tailwindcss/postcss`) and `tailwindcss` 4.0.10 | S2 |
| React and other deps | React peer 18 or 19, built with 19.0.0; clsx, lodash, luxon, react-markdown, remark-gfm, remark-math, rehype-katex, react-syntax-highlighter, usehooks-ts | S2 |
| Not used | class-variance-authority, tailwind-merge. Variants are `data-*` attributes (`data-variant`, `data-color`, `data-size`, `data-pill`) styled in 34 CSS-module files | S2, S1 |
| Build | PostCSS with custom plugins for breakpoints, `light-dark()`, mixins, `@layer` wrapping | S7 |

### 1.2 Token structure

Files, in import order, from `src/styles/index.css` [S3 to S8]: `base.css` (reset), `variables-primitive.css` (210 declarations), `variables-semantic.css` (390), `variables-components.css` (135), `tailwind-utilities.css`, `globals.css`. [INFERENCE] Counts are lines that start a custom property, counted by script.

**T1. Tiers**

| Tier | What it holds | Example |
|---|---|---|
| 1 primitive | grey ramp, alpha ramp, 7 hue ramps, hairline, elevation geometry | `--gray-500: #5d5d5d` |
| 2 semantic | text, surface, border, ring and status roles; type scale; control sizes; motion; shadows | `--color-text-secondary: light-dark(var(--gray-500), var(--gray-700))` |
| 3 component | per-component size, gutter, radius, colour | `--composer-radius: var(--radius-4xl)` |

Tailwind is reset first so the framework scales cannot leak: `--color-*: initial`, `--radius-*: initial`, `--font-weight-*: initial`, `--shadow-*: initial`, `--text-*: initial`, `--tracking-*: initial` [S4, S6].

**T2. Grey and alpha ramps** ([S3]). Light value of each grey step; the dark value mirrors it (dark `gray-100` is `#181818`, which is light `gray-900`). All 25 greys have equal red, green and blue values (no tint). `gray-500` is `#5d5d5d` in both themes.

Light value by step: 0 `#ffffff`, 25 `#fcfcfc`, 50 `#f9f9f9`, 75 `#f3f3f3`, 100 `#ededed`, 150 `#dfdfdf`, 200 `#cdcdcd`, 250 `#b9b9b9`, 300 `#afafaf`, 350 `#9f9f9f`, 400 `#8f8f8f`, 450 `#767676`, 500 `#5d5d5d`, 550 `#4f4f4f`, 600 `#414141`, 650 `#393939`, 700 `#303030`, 750 `#282828`, 800 `#212121`, 850 `#1c1c1c`, 900 `#181818`, 925 `#161616`, 950 `#131313`, 975 `#101010`, 1000 `#0d0d0d`.

Alpha ramp: `--alpha-base` is `#0d0d0d` in light and `#ffffff` in dark. 18 steps: 0, 2, 4, 5, 6, 8, 10, 12, 15, 16, 20, 25, 30, 35, 40, 50, 60, 70 per cent.

**T2b. Hue ramps** ([S3]). Each hue has 14 solid steps (25, 50, 75, 100, 200 to 900, 950, 1000) and 6 alpha steps (`a25` to `a300`, derived from the 400 step). Selected stops:

| Hue | 25 | 400 | 500 | 700 | Semantic role ([S4]) |
|---|---|---|---|---|---|
| blue | #f5faff | #0285ff | #0169cc | #003f7a | info, focus ring, link |
| green | #edfaf2 | #04b84c | #00a240 | #00692a | success |
| red | #fff0f0 | #fa423e | #e02e2a | #911e1b | danger |
| orange | #fff5f0 | #fb6a22 | #e25507 | #923b0f | warning |
| yellow | #fffbed | #ffc300 | #e0ac00 | #916f00 | caution |
| purple | #f9f5fe | #924ff7 | #8046d9 | #532d8d | discovery |
| pink | #fff4f9 | #ff66ad | #e04c91 | #963c67 | none (one code-syntax colour) |

**T3. Colour roles** (`variables-semantic.css`, [S4]). `light-dark(light, dark)`.

| Role | Token | Light | Dark |
|---|---|---|---|
| Text | `--color-text` | gray-1000 #0d0d0d | gray-1000 #ffffff |
| | `--color-text-secondary` | gray-500 #5d5d5d | gray-700 #afafaf |
| | `--color-text-tertiary` | gray-400 #8f8f8f | gray-600 #8f8f8f |
| | `--color-text-inverse` | gray-0 | gray-0 |
| Surface | `--color-surface` | gray-0 #ffffff | gray-200 #212121 |
| | `--color-surface-secondary` | gray-50 #f9f9f9 | gray-100 #181818 |
| | `--color-surface-tertiary` | gray-75 #f3f3f3 | gray-50 #131313 |
| | `--color-surface-elevated` | gray-0 #ffffff | gray-300 #303030 |
| | `--color-surface-elevated-secondary` | gray-50 | gray-400 #414141 |
| Border | `--color-border-subtle` / `--color-border` / `--color-border-strong` | alpha 5 / 10 / 15 per cent | alpha 6 / 12 / 20 per cent |
| Ring | `--color-ring` | blue-500 #0169cc | blue-400 #0285ff |
| Primary solid button | `--color-background-primary-solid` | gray-900 #181818 | gray-950 #f3f3f3 |
| Disabled | background, border, text | alpha 5, alpha 6, gray-400 | alpha 5, alpha 6, gray-500 |

Variant system: 8 colours (primary, secondary, info, warning, caution, danger, success, discovery) times 5 variants (soft, surface, solid, outline, ghost) times states (hover, active) and a ring. This yields 259 `--color-*` declarations (counted by script). Primary and secondary are grey, not a brand hue. User message bubble: `--user-message-background-color` is alpha 5 per cent (light) or 8 per cent (dark) [S5].

**T4. Type scale** ([S4], [S9] `Typography.mdx`). Weights: normal 400, medium 500, semibold 600, bold 700. All tracking tokens are `0em`. Heading weight 600, text weight 400.

| Token | Size | Line height | | Token | Size | Line height |
|---|---|---|---|---|---|---|
| heading-5xl | 72 | 72 | | text-lg | 18 | 29 |
| heading-4xl | 60 | 60 | | text-md | 16 | 24 |
| heading-3xl | 48 | 48 | | text-sm | 14 | 20 |
| heading-2xl | 36 | 42 | | text-xs | 12 | 18 |
| heading-xl | 32 | 38 | | text-2xs | 10 | 14 |
| heading-lg | 24 | 28 | | text-3xs | 8 | 12 |
| heading-md | 20 | 26 | | | | |
| heading-sm | 18 | 26 | | | | |
| heading-xs | 16 | 24 | | | | |

Stated rule [vendor, S9]: line heights "are designed to create optimal centering with `align-items: center`", "aligning to an odd or even pixel value". `b` and `strong` map to semibold. Font stack: `ui-sans-serif, -apple-system, system-ui, "Segoe UI", "Noto Sans", "Helvetica", "Arial", ...`; mono: `ui-monospace, "SFMono-Regular", "SF Mono", "Menlo", ...` [S4]. `font-synthesis-weight: none` is set [S8].

**T5. Control, spacing, radius** ([S4], [S5])

| Group | Tokens and values |
|---|---|
| Spacing, control size | `--spacing: 0.25rem` (4 px). Control sizes 3xs 22, 2xs 24, xs 26, sm 28, md 32, lg 36, xl 40, 2xl 44, 3xl 48 px. Button default `size="md"`, `variant="solid"`, `pill=true` [S1] |
| Control gutter | 2xs 6, xs 8, sm 10, md 12, lg 14, xl 16 px; pill scaling 1.33 |
| Control radius | sm 6, md 8, lg 10, xl 12 px (3xs to sm use 6; md and lg use 8; xl uses 10; 2xl uses 12) |
| Control text | sm 12, md 14, lg 16 px; icon sizes 14, 16, 18, 20, 22, 24 px |
| Radius scale | 2xs 2, xs 4, sm 6, md 8, lg 10, xl 12, 2xl 16, 3xl 20, 4xl 24 px, full 9999 |
| Component values | Avatar 28; Badge height 22 (md); Switch track 32 by 19; Alert radius 12; Menu and Popover radius 12; Menu item padding 6 by 8 px; Segmented control gap 2 px; Dialog width 250 to 450 px |
| Chat | `--chat-max-width: 800px`; `--chat-gutter` 20 px; `--composer-radius` 24 px; `--composer-background-color` is `surface-elevated` |
| Breakpoints | xs 380, sm 576, md 768, lg 1024, xl 1280, 2xl 1536 px [S7] |

**T6. Elevation and motion** ([S3], [S4])

| Token | Value |
|---|---|
| Geometry 100, 200, 300, 400 | `0 1px 2px -1px`, `0 2px 4px -1px`, `0 4px 8px -2px`, `0 8px 16px -4px` |
| Shadow alpha, light / dark | steps 100 to 400: 0.08, 0.08, 0.10, 0.12 / 0.20, 0.20, 0.36, 0.30 |
| `--shadow-hairline` | 1 px at ink 8 per cent; 0.5 px at ink 10 per cent when resolution is 1.5x or more. Dark: white 10 and 12 per cent |
| `--shadow` (floating layers) | `0 10px 15px -3px` and `0 4px 6px -4px`, black 10 per cent light, 20 per cent dark |
| Duration | `--transition-duration-basic: 150ms`, easing `ease` (one duration) |
| Easings | enter `cubic-bezier(0.19,1,0.22,1)`, exit `(0.8,0,0.4,1)`, exit-snappy `(0.65,0,0.4,1)`, move `(0.65,0,0.35,1)` |
| Hover, focus | `hover` variant applies only under `(hover: hover) and (pointer: fine)` [S8]. Focus is a `2px solid` ring, offset 2 px, colour `--color-ring` [S1] |

**T7. Theme switch** ([S9] `Dark mode.mdx`, [S8]): set `[data-theme="light"|"dark"]` on `html`; nested scopes are allowed. Colours use `light-dark()`; `color-scheme` follows the attribute. The reference example stores `"light" | "dark" | "system"` in `localStorage` and listens to `prefers-color-scheme`. Hook `useDocumentTheme` watches the attribute.

**T8. Components** (`src/components`, [S1]). 29 folders: Alert, AppsSDKUIProvider, Avatar (AvatarGroup), Badge, Button (ButtonLink, CopyButton), Checkbox, CodeBlock, DatePicker, DateRangePicker, EmptyMessage, Icon, Image, Indicator, Input, Markdown, Menu, Popover, RadioGroup, SegmentedControl, Select, SelectControl, ShimmerText, Slider, Switch, TagInput, TextLink, Textarea, Tooltip, Transition. Dialog and Modal have tokens but no component folder. Absent, and needed by a workbench: table, tabs, tree, sidebar, splitter, toast, dialog. Icons: 755 files in `Icon/svg`; the three I opened use `viewBox="0 0 24 24"` and `fill="currentColor"`; 58 file names contain `Sm`, `Xs` or `Lg`.

## 2. Written guidance and theme knobs

### 2.1 Apps SDK UI guidelines (S10)

URL read: `https://developers.openai.com/apps-sdk/concepts/design-guidelines`. The reader returned the page at `/plugins/concepts/ui-guidelines`, titled "UI guidelines".

| Topic | Rule as stated |
|---|---|
| Display modes | Inline (card, carousel), fullscreen, picture-in-picture. "Every app initially appears inline." The host composer stays overlaid in fullscreen |
| Card actions | "Limit primary actions per card: Support up to two actions maximum, with one primary CTA and one optional secondary CTA." |
| Card structure | "No deep navigation or multiple views within a card", "No nested scrolling", "No duplicate inputs" |
| Carousel, PiP | "Keep to **3-8 items per carousel**". Metadata: "Avoid showing more than two lines of text" (layout list) and "three lines max" (rules list). PiP: "Do not overload PiP with controls or static content" |
| Colour | "Use system colors for text, icons, and spatial elements like dividers." Brand accents "should not override backgrounds or text colors". "Avoid custom gradients or patterns that break ChatGPT's minimal look." "Use brand accent colors on primary buttons inside app display modes." |
| Typography | "Always inherit the system font stack." "Limit variation in font size as much as possible, preferring body and body-small sizes." "Don't use custom fonts, even in full screen modes." Bold, italic or highlight "only within content areas, not for structural UI" |
| Spacing | "Use system grid spacing", "avoid cramming or edge-to-edge text", "Respect system specified corner rounds when possible" |
| Icons | "system icons or custom iconography ... monochromatic and outlined"; do not add your own logo, the host adds it |
| Accessibility | "Text and background must maintain a minimum contrast ratio (WCAG AA)"; alt text for images; "Support text resizing without breaking layouts" |

The host passes `window.openai.theme` as `"light" | "dark"`, plus `displayMode`, `maxHeight`, `safeArea` and `locale` [S14]. It passes no token values. The widget gets the look from the SDK package.

### 2.2 ChatKit theme options (S11, S12)

`openai/chatkit-js`: Apache-2.0, 1,971 stars, pushed 2026-07-31T23:57:41Z; `@openai/chatkit` 1.9.0. The `ThemeOption` type in `packages/chatkit/types/index.d.ts` exposes these knobs and no others:

| Knob | Values | Default |
|---|---|---|
| `colorScheme` | `light`, `dark` | `light` |
| `radius` | `pill`, `round`, `soft`, `sharp` | `pill` |
| `density` | `compact`, `normal`, `spacious` | `normal` |
| `typography.baseSize` | 14, 15, 16, 17, 18 px | not stated |
| `typography.fontFamily`, `fontFamilyMono`, `fontSources[]` | name; webfont objects (family, src, weight, style, display, unicodeRange) | not stated |
| `color.accent` | `primary` (any CSS colour), `level` 0, 1, 2 or 3 | not stated |
| `color.grayscale` | `hue` 0 to 360, `tint` 0 to 9, `shade` -4 to 4 | not stated |
| `color.surface` | `background`, `foreground` | not stated |

## 3. Typeface

| Fact | Source |
|---|---|
| OpenAI Sans "blends geometric precision and functionality with a rounded, approachable character"; five core weights (Light, Regular, Medium, Semibold, Bold) each with an italic; OpenType ligatures, tabular figures and case-sensitive punctuation [vendor] | S13 (first party, read 2026-11-18) |
| Access: the page says "Get access to OpenAI Sans through our full design guidelines" at `brand.openai.com`. Whether a third party may use it in a product: **Insufficient data** (I did not open `brand.openai.com`; the usage terms on the page cover OpenAI marks) | S13 |
| Made with ABC Dinamo; "six or seven" earlier typefaces to be consolidated; "feeds through into the interface and presentation of ChatGPT in all its forms" (designers quoted by a magazine, secondary) | S15 |
| Shipped files: `OpenAISans-Regular`, `-Medium`, `-Semibold` as `woff2`, weights 400, 500, 600, `font-display: swap`, with an Arial-based fallback face using `size-adjust` 103.185 per cent (400), 103.634 (500), 97.2956 (600) | S16 (signed-out CSS) |
| It is not the default: `--font-openai-sans` is `"OpenAI Sans", var(--font-sans-default)` and applies only through `.font-openai-sans` and `--font-content`. The default UI stack in the browser build is `-apple-system-body, ui-sans-serif, -apple-system, system-ui, "Segoe UI", "Helvetica", "Apple Color Emoji", "Arial", sans-serif, ...`. Where `.font-openai-sans` is applied: **Insufficient data** (static CSS shows the class, not its use) | S16 |

## 4. The shipped web app (signed-out page)

Read with `curl` on 2026-11-18 about 14:57 UTC, signed out, no login, no bot check met (HTTP 200). No browser was started. Pages: `https://chatgpt.com/` (737,062 bytes) and its one stylesheet `https://chatgpt.com/cdn/assets/0de37437504c.css` (2,317,267 bytes, banner "tailwindcss v4.3.3"). The `html` tag carries `data-theme="light"`, `class="chatgpt-theme"`, `data-appearance-preset="codex"`, `data-codex-window-type="browser"`, `data-codex-cli-version="0.171.0-alpha.12"`, `data-build="84e67d4e..."` [S16].

[INFERENCE] The attribute names show that the web page and the Codex apps run one UI code base in four window types. The CSS mentions `browser` 289 times, `electron` 110, `extension` 91 and `chrome-extension` 82. The `extension` type reads `--vscode-*` variables.

**T9. Values read from the served CSS** (all "light / dark" where two are given)

| Item | Value | Where in the CSS |
|---|---|---|
| Shared with the SDK | `--gray-0` to `--gray-1000` (25 names, same hex), `--alpha-*`, hue ramps, `--radius-*-base` 2, 4, 6, 8, 10, 12, 16, 20, 24 px, `--spacing` 0.25rem, `--shadow-100` to `-400` geometry, `--cubic-*` easings, `--control-size-*` 22 to 48 px, `--control-gutter-*`. Added in the shipped file: `--control-size-4xs` 20 px; `--transition-duration-moderate` 0.2 s and `-relaxed` 0.3 s; `--corner-radius-scale` 1 (multiplies every radius); `--border-width-hairline` 0.5 px | `:root,:host`, `:where(:root),:where([data-theme])` |
| Breakpoints | xs 20rem, sm 40rem, md 48rem, lg 64rem, xl 80rem, 2xl 96rem (320, 640, 768, 1024, 1280, 1536 px); SDK has 380 and 576 for xs and sm | `--breakpoint-*` |
| Page background | `--app-color-background-surface` `#fcfcfc` / `#000000`; elevated `#ffffff` / `#1b1b1b` and `#f3f3f3` / `#303030`; editor `#f9f9f9` / `#212121` | inline `data-codex-app-themes` style |
| Text | `#0d0d0d` / `#ededed`; secondary `#5d5d5d` / `#cdcdcd`; tertiary `#8f8f8f` / `#afafaf`. In the browser build `--color-text` is `gray-950` (`#131313` / `#f3f3f3`) | inline style; `[data-codex-window-type=browser] *` |
| Border | `#0000001a` (10 per cent) / `#ffffff26` (15); light `#0000000d` / `#ffffff0d` (5); heavy `#00000026` / `#ffffff33` | inline style |
| Primary button | background `#0d0d0d` / `#ededed`, text `#ffffff` / `#0d0d0d`; secondary `#f3f3f3` / `#303030`; tertiary transparent | inline style |
| Accent | `--codex-base-accent` `#3a83f7`; `--chatgpt-blue-400` `#3a83f7`, 500 `#2c67c5`; accent text `#2c67c5`; accent background `#e8f3fe` / `#133463`; focus border `#3a83f7` | inline style; `--chatgpt-blue-*` |
| Theme inputs | `--codex-base-accent`, `--codex-base-ink` (`#0d0d0d` / `#ededed`), `--codex-base-surface` (`#fcfcfc` / `#000000`), `--codex-base-contrast` (45 / 60) | inline style |
| Font size and tracking | Browser build: `--text-base` 1rem (16 px, chat text); `--text-sm` 13 px; `--text-xs` 12 px; `--text-lg` 1.125rem; `--text-xl` 1.25rem; sidebar rows set `--text-base` to `--text-sm` (13 px, line height 20 px). At `:root`: 14, 12 and 11 px; `html` line height 1.5. Tracking at `:root`: normal 0em, tight -0.025em, wide 0.025em; all `normal` in the browser build | `[data-codex-window-type=browser]`; `:root,:host`; `html` |
| Conversation column | `--thread-content-max-width` 48rem (768 px); compact 40rem (640 px); `--thread-gutter` 16 px; `--thread-composer-bottom-inset` 24 px; wide Markdown blocks `56rem` (896 px) | `[data-codex-window-type=browser] body` |
| Composer | `--composer-radius` 28 px (`spacing * 7`), `--composer-corner-shape: superellipse(1.1)`; padding `15px 18px 16px`; single-line radius 28 px; `--spacing-token-button-composer` 36 px (`spacing * 9`) in the browser build, 28 px at `:root`, small 20 px | same |
| Sidebar, toolbar, rows | `--spacing-token-sidebar: clamp(240px, 275px, min(520px, calc(100vw - 320px)))`; nav row 36 px; row padding 6 px vertical; section gap 20 px; `--height-toolbar` 52 px (browser) or 46 px; message row 40 px; page search 44 px; menu item 36 or 40 px | `.sidebar-navigation`; `[data-codex-window-type=browser]` |
| Radius in use | Popover, modal, dialog, alert: `--radius-2xl` 16 px. `--control-radius-md` is `--radius-lg` 10 px. `--radius-button-action` and `--radius-button-toolbar` are `--radius-full` in the browser build | same |
| Shadow tokens | `xs` `0 1px 2px 0 #0000000d`; `sm` `0 1px 2px -1px #00000014`; `md` `0 2px 4px -1px #00000014`; `lg` `0 4px 8px -2px #0000001a`; `xl` `0 8px 16px -4px #0000001f`; `2xl` `0 16px 32px -8px #00000030`; `card` `0 4px 16px 0 #0000000d`; `xl-spread` adds a 0.5 px border ring | `:root,:host` |
| Presets | 28 named appearance presets re-map the same hue names (e.g. `--blue-400` becomes `#89b4fa`, `#7aa2f7`, `#81a1c1` in other presets): absolutely, ayu, catppuccin, dracula, everforest, github, gruvbox, linear, lobster, material, matrix, monokai, night-owl, nord, notion, og, one, oscurange, proof, raycast, rose-pine, sentry, solarized, temple, tokyo-night, vercel, vscode-plus, xcode | `[data-appearance-preset=...]` |

Not found: a `--sidebar-width` token (the width is the clamp above) and a composer height (it is set by rows and padding). **Insufficient data** for rendered heights and for light or dark values of tokens that only appear inside theme presets.

**T10. Totals in the served stylesheet** (regex script over the CSS text, 2026-11-18). The file is the whole web app plus Codex UI, not only the landing page. Used or unused on the signed-out page is **not measured**.

| Measure | Count | Note |
|---|---|---|
| Distinct custom-property names | 2,720 (902 start with `--color`) | includes presets |
| Distinct hex values outside presets and KaTeX | 613 (467 after dropping alpha digits; 67 neutral, 400 chromatic) | |
| Distinct literal `font-size` values in px or rem | 38, from 1 px to 142 px | token sizes excluded |
| `text-*` size utilities | 107, of which 54 arbitrary values | Tailwind emits only used utilities |
| Distinct `border-radius` values | 146 | |
| `rounded-*` utilities | 146, of which 67 arbitrary (26 distinct px values, 1 to 48) | |
| Distinct `box-shadow` values | 88; 25 distinct `shadow-*` utilities | |

## 5. Codex and the ChatGPT desktop app (S17)

| Question | What OpenAI states or what is in the repo |
|---|---|
| Product | "ChatGPT desktop app": "Run projects in parallel, work with files, use your computer" [vendor, `developers.openai.com/codex/app.md`]. The same page offers "ChatGPT or Codex" in one app |
| Appearance settings | "In **Settings**, you can change the app appearance by choosing a base theme, adjusting accent, background, and foreground colors, and changing the UI and code fonts. You can also share your custom theme" [vendor, `codex/app/settings.md`] |
| Shell and shared UI | Shell: **Insufficient data** from OpenAI text; the CSS names a window type `electron` (T9). Shared UI with the web: not stated. [INFERENCE] from `data-codex-window-type="browser"` and `data-appearance-preset="codex"` on chatgpt.com |
| `openai/codex` repo | Apache-2.0, 135,773 stars, pushed 2026-11-18T14:53:36Z, Rust. No React or desktop UI source. It holds a terminal UI (`codex-rs/tui`) with 6 syntax themes (`ada`, `babbage`, `curie`, `cushman`, `dali`, `davinci` as `.tmTheme`), `theme_picker.rs`, and `tui/assets/inline_visualization/visualize.css` (35,839 bytes): a shadcn-style contract (`--background`, `--foreground`, `--card`, `--primary`, `--muted`, `--border`) that falls back from host variables such as `--color-background-primary` and `--color-text-info` |

## 6. "Clean" in numbers

M-numbers refer to the tables named. "ezcross today" and "proposed" come from [design-system.md](design-system.md) sections 1 and 3.

| # | Measure | OpenAI value | Source table | ezcross today | Proposed |
|---|---|---|---|---|---|
| M1 | Grey steps | 25, one ramp | T2 | not measured | not stated |
| M2 | Tinted greys | 0 of 25 (all r=g=b) | T2 | not measured | not stated |
| M3 | Hue ramps | 7 (6 status roles; pink has no role, one code-syntax colour) | T2b | one green accent shared with IoE | one new accent, at most 8 chart hues |
| M4 | Colour only for status, focus, link | Yes for components: primary and secondary are grey, blue is ring, link, info | T3 | not measured | not stated |
| M5 | Border strengths | 3 (5, 10, 15 per cent ink; 18 alpha steps) | T3 | not measured | not stated |
| M6 | Surfaces by border against shadow | Border or tint on all content surfaces; drop shadow on 4 floating components (Menu, Popover, Select, Tooltip) and 2 thumbs (Switch, SegmentedControl). 19 of 34 component stylesheets use a border and 18 use `box-shadow`; Alert and Input draw their border as a 1 px inset `box-shadow` | T6, S1 | not measured | not stated |
| M7 | Type sizes | 13 distinct sizes in 15 tokens (9 headings, 6 text); controls use only 12, 14, 16 | T4, T5 | 12 to 14 and 13 to 15, by width; smallest 10 | 13 base, 12 smallest |
| M8 | Weights, tracking | 4 weights (400, 500, 600, 700); text 400; tracking 0 on all steps | T4 | not measured | not stated |
| M9 | Radius range | 2 to 24 px (9 steps plus full); controls 6 to 12; composer 24 (SDK) or 28 (shipped) | T5, T9 | 6, 8, 10, 14, 18, 22 (6 sizes); cards 18; default button pill | 4 controls, 6 panels, no pills |
| M10 | Control heights | 9 steps, 22 to 48; default 32; shipped adds 20 | T5, T9 | 36, 40, 44; default 40 | 24, 28, 32; default 28 |
| M11 | Motion | 1 duration in SDK (150 ms), 3 shipped (150, 200, 300); 4 custom curves | T6, T9 | not measured | not stated |
| M12 | Breakpoints | 6 (SDK 380 to 1536; shipped 320 to 1536) | T5, T9 | not measured | not stated |
| M13 | Token count | 735 declarations in 3 files | T1 | 434 custom properties in one file | three tiers |
| M14 | Shipped totals | 613 hex, 38 literal font sizes, 146 radius values, 88 shadow values | T10 | not comparable | not stated |
| M15 | Contrast I computed from T2, T3 | `#0d0d0d` on white 19.4:1; secondary `#5d5d5d` on white 6.6:1; tertiary `#8f8f8f` on white 3.2:1 (below 4.5:1); tertiary `#8f8f8f` on dark `#212121` 5.0:1; blue-500 `#0169cc` on white 5.4:1; green-500 `#00a240` on white 3.4:1; red-500 `#e02e2a` on white 4.6:1 | T3 | not measured | WCAG 4.5:1 text, 3:1 component |

[INFERENCE] The pattern behind M1 to M8 is: few neutral steps, one structural accent, status colours reserved for meaning, borders as translucent ink, one weight for body, no tracking. M13 and M14 show the opposite of "fewer tokens": the system is strict because the scales are closed and generated, not because the files are short. M15 shows that OpenAI's own tertiary text in light mode fails 4.5:1; it is used for placeholders (`::placeholder` uses `--color-text-tertiary` [S8]).

## What to copy

Fit: **W** = fits a dense workbench (13 px text, 28 px controls). **C** = chat surface only. **P** = fits the agent panel only.

| Lesson | Evidence | How it applies to a workbench with an agent panel | Fit |
|---|---|---|---|
| Reset the framework scales so only your steps exist | `--color-*`, `--radius-*`, `--shadow-*`, `--font-weight-*`, `--text-*: initial` in S6 | Run the same reset in Tailwind 4 so that no class can use an off-scale value. Targets the 86 hard-coded hex and 20 hard-coded radii counted in design-system.md section 1 | W |
| Three token tiers with component tokens last | T1: 210, 390, 135 declarations | Matches the proposed three tiers. Put sizes and gutters of each component in tier 3 | W |
| One untinted grey ramp, flipped with `light-dark()` | T2: 25 steps, all r=g=b; dark mirrors light | Single source for light and dark. Roles need far fewer than 25 steps; pick the ones the roles use | W |
| Borders are translucent ink at 3 strengths | T3: 5, 10, 15 per cent light; 6, 12, 20 dark | Dense tables and panels need hairlines that work on any surface. Add 0.5 px at 1.5x screens (T6) | W |
| Elevation shadow only on floating layers | M6: 4 components | Menus, popovers, tooltips and the agent panel's popups get a shadow. Docked panels and canvas toolbars use a border | W |
| Primary action is near-black, accent is for focus and status | T3: primary solid `#181818`; ring is blue | Keeps the owner's new accent for focus, selection and links. Avoids a coloured button on every toolbar | W |
| Control ladder in 2 px steps from 22 to 32, radius tied to size | T5: 22, 24, 26, 28, 32; control radius 6, 8, 10, 12 | The proposed 24, 28, 32 are three of these steps. The SDK default of 32 is above the proposed 28 default, so set `md` to 28. Use two radius steps (4 and 6) per the proposal, but keep radius as a function of size | W |
| Fixed type, weight 400 body, 500 controls, 600 headings, tracking 0, even line heights | T4; S9 line-height rule | Fixed sizes (no `clamp()`), three weights. Even line heights centre icons in 28 px controls. The shipped browser build moves UI text to 13 px and keeps 16 px for chat text (T9), which supports 13 px UI plus a larger agent message size | W |
| One 150 ms duration and a few named curves; hover only on real pointers | T6 | Replaces ad hoc transitions. The `hover` guard stops sticky hover on touch laptops | W |
| `data-theme` on `html`, nested scopes, `system` mode stored by the app | T7 | Same switch works in Electron and in a browser. Add high contrast separately; OpenAI's pages show only light and dark | W |
| Generate state tokens from role, variant and state | T3: 8 by 5 by states = 259 tokens | Generate hover and active tokens by script. Trim to 3 variants (solid, outline, ghost) for a workbench [INFERENCE] | W |
| Theme from few inputs: accent, background, foreground, contrast | S16: `--codex-base-accent`, `-ink`, `-surface`, `-contrast`; S11 knobs; S17 settings text | If user themes are wanted, derive the palette from 3 colours and one contrast value. 28 presets show it scales | W |
| Chat measures: column 768 px (shipped) or 800 px (SDK), composer radius 24 to 28 px, user bubble at 5 per cent ink | T5, T9 | Use inside the agent panel only. A workbench canvas needs no reading column | P |
| Inline-card rules: two actions, no tabs, no nested scroll, 3 to 8 items | S10 | Good for result cards in the agent panel. Wrong for the canvas and results pages, which need tabs, tables and scrolling | P |
| Pill buttons by default | `pill=true` in S1; `--radius-button-action` full in shipped browser build | Chat only. The proposal has no pills and a workbench has far more buttons per screen | C |
| System fonts by default; custom font opt-in | T4, S16, S10 "Don't use custom fonts" | Supports the system-font option in decision 2. The embedding rule applies to partner widgets, not to the app's own shell | W |
| Icons: 24 px box, `currentColor`, size variants by purpose | T8: 755 files, 58 with `Sm`, `Xs` or `Lg` | Keep Lucide. Copy the habit of separate small drawings for 16 px use | W |

## Limits of this study

- **Published SDK only, version 0.2.2** (last push 2026-05-20). The shipped app has moved on: 28 and 36 px composer buttons and 13 px UI text are not in the SDK.
- **Shipped CSS is a build artefact.** Its file name is a hash and changes with each build (`data-build` `84e67d4e...`). It covers the web app and Codex UI, so counts in T10 are not counts for one screen. Defined against rendered: not measured.
- **Declared tokens only.** I did not compute layout, so composer height and rendered row heights are not measured. `calc(var(--spacing) * N)` values are my arithmetic with `--spacing` at 4 px.
- **Not read:** signed-in ChatGPT, native mobile apps, ChatKit's hosted CSS (only its types and docs), the Figma community file, `brand.openai.com`.
- **OpenAI Sans licence for third parties:** Insufficient data. Electron shell and shared code base: not stated by OpenAI in the pages I read; section 4 is an inference from attribute names.
- **Contrast figures (M15)** are my calculation (WCAG 2.x formula) on the hex values in T2 and T3, for the pairs shown. The magazine quotes about OpenAI Sans are second-hand (S15).
- **Counts** (tokens, utilities, T10) come from scripts that match CSS text with regular expressions. They can miss rules inside nested at-rules.

## Sources

Read on 2026-11-18. GitHub facts from `gh api` on that date.

- S1 `https://github.com/openai/apps-sdk-ui` (tree, releases, tags, licence, stars, `Button.tsx`, `Button.module.css`, component CSS modules); last commit on `main` 0f00143, 2026-05-05
- S2 to S9, all under `https://github.com/openai/apps-sdk-ui/blob/main/`: S2 `package.json`; S3 `src/styles/variables-primitive.css`; S4 `src/styles/variables-semantic.css`; S5 `src/styles/variables-components.css`; S6 `src/styles/tailwind-utilities.css`; S7 `postcss.config.mjs`; S8 `src/styles/base.css` and `globals.css`; S9 `src/Typography.mdx` and `src/Dark%20mode.mdx`
- S10 `https://developers.openai.com/apps-sdk/concepts/design-guidelines` (served as `https://developers.openai.com/plugins/concepts/ui-guidelines`)
- S11 `https://github.com/openai/chatkit-js/blob/main/packages/chatkit/types/index.d.ts`
- S12 `https://github.com/openai/chatkit-js/blob/main/packages/docs/src/content/docs/customize.mdx`
- S13 `https://openai.com/brand/`
- S14 `https://developers.openai.com/plugins/reference.md`
- S15 `https://www.wallpaper.com/tech/openai-has-undergone-its-first-ever-rebrand-giving-fresh-life-to-chatgpt-interactions` (secondary, 2025-02-04); `https://www.theverge.com/news/606176/openai-new-logo-font-typeface-sans`
- S16 `https://chatgpt.com/` and `https://chatgpt.com/cdn/assets/0de37437504c.css`, signed out, fetched with `curl` 2026-11-18 (about 14:57 UTC)
- S17 `https://developers.openai.com/codex/app.md`, `https://developers.openai.com/codex/app/settings.md`, `https://github.com/openai/codex` (tree, `codex-rs/tui/assets/inline_visualization/visualize.css`)
