# Design systems of real desktop workbench apps, read from their source

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18. Every file was read from the default branch of the project's own repository on that day (GitHub raw files and the contents API), or from the vendor's own documentation. Keys such as [VS2] point to the "Sources" section. "Insufficient data" means I looked and the primary source does not say.

Not repeated here: the stack and UX-pattern survey in [ui-stack.md](ui-stack.md) (section 4), the library counts across 33 frontends in [component-app-survey.md](component-app-survey.md), and the shell survey in [desktop-app-survey.md](desktop-app-survey.md). This note adds the design layer: kit, tokens, type, density, icons, themes.

## 0. Findings in one page

1. **Workbench type is small.** Of 11 apps that state a pixel base, 5 are at 13 px or below (VS Code 13, Positron 13, JupyterLab 13, Insomnia 13 by default, GitHub Desktop 12) and 9 are at 14 px or below. Only Goose and Zed state 16. Sources in the table, column (d).
2. **Controls are short where a height is stated.** VS Code explorer rows 22 px, Zed default button 22 px, Blender widget unit 20 px, GitHub Desktop buttons 25 px, Beekeeper inputs 26 px. The exceptions are Goose and Jan (36 px, shadcn style) and Home Assistant (40 px). Column (e).
3. **System fonts go with small type.** 6 of 16 apps use an OS font stack, and every one of them has a base of 14 px or less. 9 of 16 ship or name a brand font first, 6 of those 9 in the Inter family. Column (d).
4. **Headless primitives only appear in Tailwind apps.** 6 of 16 build their own components on a headless library (Radix 2, React Aria Components 1, Headless UI 1, Reka UI 1, Base UI 1). All 6 Tailwind apps in the sample do this, and none of the 7 CSS or SCSS apps does. 6 more write their own widgets with no library at all. Column (a), (b).
5. **Tokens are CSS custom properties in 13 of 16 apps.** The three exceptions keep tokens elsewhere: Grafana in a JavaScript theme object, Zed in JSON (141 style keys per theme), Blender in C structs and XML. Column (c).
6. **Every app with data ships at least a light and a dark theme.** 14 apps have a countable set (2 to 18 themes). 10 follow the operating system setting and 1 more probably does. 7 confirm user themes. Column (g).
7. **The shadcn pattern in the sister platform is the AI-chat pattern.** Goose and Jan use `components.json` with the `new-york` style, Radix, cva and Tailwind 4. They have the tallest buttons in the sample after Home Assistant, and Jan uses pill buttons. The dense workbenches do not use this shape.
8. **Closed apps publish process, not values.** Linear replaced 98 per-theme colour variables with 3 inputs in LCH; Slack moved to RGB-triplet CSS variables with OS sync; Figma UI3 gives resizable panels and 200 icons. None publishes a pixel size. Section 3.

## 1. Method

- 16 open-source apps, chosen to cover data-dense workbenches and Electron apps: VS Code, Positron, JupyterLab (with JupyterLab Desktop), GitHub Desktop, Grafana, Goose, Jan, Zed, Obsidian (documented CSS variables only, core is closed), Insomnia, KittyCAD modeling app, ComfyUI frontend, Home Assistant frontend, Logseq, Beekeeper Studio, Blender. DBeaver was skipped as asked.
- A cell gives what the file states. Where a value is computed from a Tailwind class (for example `h-9`), I mark the arithmetic as [INFERENCE].
- "Base" means the font size the app sets for body or UI text in its own stylesheet or theme code. Where several sizes exist and no source names the base, I say so.
- GitHub code search was rate-limited during the work. Some facts rest on file reads only, so they are lower bounds (for example "no UI kit found" means none in the package files I read).
- Not a random sample. It is the list in the assignment plus what the files led to.

## 2. Comparison table

Columns: (a) component layer, (b) styling method, (c) token store and naming, with shipped theme count, (d) typeface and base size, (e) density, (f) icons and licence, (g) follows OS theme / user themes.

| App (shell) | (a) Component layer | (b) Styling | (c) Tokens and shipped themes | (d) Typeface, base, mono | (e) Density | (f) Icons, licence | (g) OS theme / user themes |
|---|---|---|---|---|---|---|---|
| **VS Code** (Electron [VS1]) | Own widgets in `src/vs/base/browser/ui`; no UI-kit dependency in root `package.json` [VS1][VS10] | Plain CSS files; colours exposed as `--vscode-*` variables [VS7] | Dotted ids such as `editor.foreground` become `--vscode-editor-foreground` [VS7]. 10 theme files in `theme-defaults`; defaults are "Dark 2026" and "Light 2026" plus 2 high-contrast [VS5][VS6] | System stacks per OS (`-apple-system`; `Segoe WPC`, `Segoe UI`; `system-ui`, `Ubuntu`) [VS2]. Base 13 px, line-height 1.4em [VS2]. Editor mono: Menlo (macOS), Consolas (Windows), Droid Sans Mono (Linux); size 12 px macOS, 14 px elsewhere [VS3] | Explorer row 22 px [VS4] | Codicons, CC-BY-4.0 [VS8] | OS: yes, `window.autoDetectColorScheme` [VS5]. User themes: yes, theme extensions [VS9] |
| **Positron** (VS Code fork; shell Insufficient data) | Own React components in `positronComponents` on the VS Code base; no UI kit in `package.json` [PO1][PO3] | Plain CSS; same `style.css` as VS Code [PO2] | Insufficient data on Positron-specific tokens; shipped theme count Insufficient data | System stacks, base 13 px [PO2]. Mono Insufficient data | Insufficient data | Codicons (dependency `@vscode/codicons`) [PO1]; licence as VS Code [VS8] | Insufficient data / Insufficient data |
| **JupyterLab** and **JupyterLab Desktop** (Electron ^42.4.0 [JL6]) | Lumino widgets plus React and `@jupyter/web-components` [JL2] | CSS variables in plain CSS; `typestyle` also a dependency [JL1][JL2] | `--jp-*` names, numbered tiers (`--jp-ui-font-size0..3`) [JL1]. 3 themes: light, dark, dark high contrast [JL4] | System stack (`system-ui`, `Segoe UI`) [JL1]. UI base 13 px, content 14 px, data grid 12 px [JL1]. Mono: menlo, consolas, DejaVu Sans Mono, code 13 px, line 1.3077 [JL1] | Status bar 24 px, code line 17 px, border radius 2 px [JL1]. Control height Insufficient data | Insufficient data on the icon set licence | OS: yes, `adaptive-theme`, default off [JL3]. User themes: yes, theme plugins [JL5] |
| **GitHub Desktop** (Electron 44.9.1 [GD4]) | Own React components; floating-ui, react-virtualized, no UI kit [GD3] | SCSS with CSS variables; Primer colour constants [GD1] | Role names (`--text-color`, `--background-color`, `--button-*`) [GD1]. 2 themes, light and dark [GD2][GD6] | `system-ui` stack [GD1]. Base 12 px (sm 11, md 14, xs 9) [GD1]. Mono: `SFMono-Regular`, Consolas, Menlo [GD1] | Button 25 px, text field 25 px, tab bar 29 px, radius 6 px, spacing unit 10 px [GD1] | Octicons, repo licence MIT [GD5][GD7] | OS: yes, `ApplicationTheme.System` [GD2]. User themes: none found, fixed enum [GD2] |
| **Grafana** (web server) | Own `@grafana/ui` with `react-aria` (3 packages), `@floating-ui/react`, react-select, rc-component [GR5] | Emotion CSS-in-JS [GR5] | JS theme object (`createTheme`, colours, shape, spacing, components) [GR1][GR2]. 18 theme definition files, one of them `debug` [GR6] | Inter, Helvetica, Arial; base 14 px, `htmlFontSize` 14; mono Roboto Mono [GR1]. Bundling of the font files not checked | Grid unit 8 px; `components.height` sm 3, md 4, lg 6 units, so 24, 32, 48 px [INFERENCE: units times grid] [GR2][GR3]. Radius 4, 6, 10 px [GR4] | Unicons (IconScout Simple License) plus custom, mono and solid sets [GR7][GR8] | OS: yes, `prefers-color-scheme` when user theme is `system` [GR9]. User themes: Insufficient data |
| **Goose** (Electron 45.3.2 [GO1]) | Radix primitives plus shadcn pattern (cva, clsx, tailwind-merge) [GO1][GO2] | Tailwind 4 [GO1][GO3] | MCP-style semantic tokens `--color-background-primary`, `--color-text-secondary`, `--color-border-*`, `--color-ring-*` [GO3][GO4]. 3 themes: light, dark, aura [GO6] | `Cash Sans`, loaded from a remote CDN [GO3][GO4]. Token `text-md` 1rem (16 px), `text-sm` 0.875rem; mono is bare `monospace` [GO4] | Button `h-9` default, `h-8` sm, `h-6` xs; 36 px is [INFERENCE: 9 times 4 px] [GO5]. Radius 2, 4, 8, 12, 16 px [GO4] | lucide-react (ISC), Radix icons (MIT), react-icons [GO1][GO10] | OS: yes, `system` preference [GO6]. User themes: Insufficient data |
| **Jan** (Tauri 2 [JA1]) | Radix primitives plus shadcn pattern [JA1][JA3] | Tailwind 4 [JA1][JA2] | shadcn names (`--background`, `--foreground`, `--card`, `--sidebar-*`) [JA2]. 2 themes via `:root` and `.dark` [JA2] | Inter [JA2]. Body `text-sm`, the file's own comment says about 14 px [JA2]. Mono Insufficient data | Button `h-9` (36 px, [INFERENCE]), pill shape (`rounded-full`) [JA4] | Tabler (MIT) and lucide-react (ISC) [JA1] | OS: yes, `auto` theme [JA5]. User themes: Insufficient data |
| **Zed** (native, GPUI) | Own: GPUI framework and `crates/ui` [ZE2][ZE3] | Rust styling, no CSS; theme JSON [ZE4] | Theme JSON with a published schema (`v0.2.0`), 141 style keys such as `border.focused` [ZE4]. 11 themes: One 2, Ayu 3, Gruvbox 6 [ZE4] | `.ZedSans` is IBM Plex Sans, bundled; `ui_font_size` 16; mono Lilex bundled, `buffer_font_size` 15 [ZE1][ZE6] | Three density modes: compact, default, comfortable [ZE2]. Button heights 32, 28, 22 (default), 18, 16 px [ZE3] | Lucide (ISC) listed in `assets/icons/LICENSES` [ZE5] | OS: yes, `"mode": "system"` [ZE1]. User themes: yes, extensions, local JSON, theme builder [ZE7] |
| **Obsidian** (shell Insufficient data) | Insufficient data (closed core; docs give CSS variables only) [OB1] | CSS variables, hundreds documented [OB9] | `--color-base-00` to `-100`, `--size-4-1` on a 4 px grid, `-rgb` suffix variants [OB3][OB4]. 2 colour schemes, light and dark [OB7] | Family variables `--font-interface-theme`, `--font-monospace-theme`; defaults Insufficient data. UI sizes 12, 13, 15, 20 px; editor 16 px; no single base is named [OB1] | `--input-height` exists, value Insufficient data [OB6]. Radius 4, 8, 12, 16 px [OB5] | Lucide, ISC [OB2][OB10] | OS: yes, default is "adapt to your operating system" [OB7]. User themes: yes, community themes [OB8] |
| **Insomnia** (Electron 43.2.0 [IN1]) | `react-aria-components` and `react-aria` [IN1] | Tailwind 4 with `tailwind-variants`, plus a large `main.css` [IN1][IN2] | `--hl-*` highlight steps, `--color-font`, `--font-size-xxs..xxxl` [IN2]. 18 theme files [IN6] | System stack (`-apple-system`, `Segoe UI`, `Ubuntu`) [IN2]. Base: user setting `fontSize`, default 13, written to `html` as px; `styles.css` also sets `html` 11 px [IN3][IN4][IN5]. Mono: Menlo, Monaco, Consolas [IN2] | Insufficient data | Font Awesome Free; icons CC BY 4.0, fonts SIL OFL 1.1 [IN1][IN7] | OS: yes, `autoDetectColorScheme`, default false [IN5]. User themes: yes, plugin themes [IN6] |
| **KittyCAD modeling app** (Electron ^40.8.5 [KC1]) | Headless UI 1.7 plus own `@kittycad/ui-components` (Lit) [KC1][KC5] | Tailwind 3.4, dark mode by class [KC1][KC2] | Colour scales named `chalkboard-*` as CSS variables; `primary` in OKLCH [KC2][KC3]. 2 themes, light and dark [KC4] | Inter first in the stack [KC2]. Base Insufficient data. Mono: "Source Code VF", Menlo, Monaco [KC3] | Insufficient data | Own inline SVG components; icon licence Insufficient data [KC6] | OS: yes, `Themes.System` with `prefers-color-scheme` [KC4]. User themes: Insufficient data |
| **ComfyUI frontend** (web; shell Insufficient data) | Reka UI (Vue headless) with cva [CF4][CF6]. The README names a PrimeUI plugin and GitHub code search finds 22 hits for `primevue`, so PrimeVue is probably still in use [CF1][CF7] | Tailwind 4 in a shared `@comfyorg/design-system` package [CF1] | shadcn-like names (`--background`, `--card`, `--primary`), palette steps `charcoal-100..` [CF3]. 8 built-in presets: dark, light, classic, solarized, arc, nord, github, fennec [CF5] | Inter, bundled woff2 [CF2]. Base Insufficient data (node title 0.75rem, `text-2xs` 0.625rem) [CF3]. Mono Insufficient data | Insufficient data | Comfy set plus Lucide via Iconify; Lucide is ISC [CF1][CF4] | OS: Insufficient data. User themes: Insufficient data |
| **Home Assistant frontend** (web) | Lit elements `ha-*` on a Web Awesome fork [HA3] | Lit `css` with CSS variables [HA1] | `--ha-font-size-*`, `--ha-space-1..`, `--ha-border-radius-*` [HA1][HA2]. 2 themes, light and dark [HA5] | Roboto (bundled `roboto-fontface`); `html` base 14 px; mono is bare `monospace` [HA1][HA3] | Button 40 px default [HA4]. Space unit 4 px, radius 4 to 36 px [HA2] | Material Design Icons, Apache 2.0 [HA3][HA7] | OS: "Auto" mode in the profile; that it reads the OS is [INFERENCE] [HA6]. User themes: yes, YAML themes [HA5] |
| **Logseq** (Electron directory in `src` [LS5]) | ClojureScript with Rum [LS6]; own `shui` components and `@base-ui/react` [LS1][LS2] | Tailwind 4 plus Radix Colors CSS [LS1][LS2] | Radix colour scales exposed as variables [LS2]. Theme count Insufficient data | Inter var; mono MonoLisa, Fira Code, Monaco, Menlo [LS3]. Base Insufficient data | Insufficient data | Tabler Icons (MIT) [LS1][LS4] | Insufficient data / Insufficient data |
| **Beekeeper Studio** (Electron 44.9.1 [BK1]) | Own Vue 2 components; no UI kit matched [BK1] | SCSS with CSS variables [BK2] | Radix Colors 12-step scale with semantic names such as `bg-base`, `border-subtle` [BK3]. 4 theme folders, each with a manifest [BK4] | System stack and `ui-monospace` stack; `$base-font-size` 0.875rem, commented "~14px" [BK2] | Input height 26 px, tab 2.4rem, status bar 2.6rem [BK2] | `material-icons` (Apache-2.0) plus `simple-icons` [BK1][BK5] | Insufficient data / Insufficient data |
| **Blender** (native C and C++) | Own UI toolkit; widget unit is 20 px at 1x scale [BL1] | Native drawing; theme in C defaults and XML [BL3][BL4] | Theme XML presets `Blender_Dark.xml`, `Blender_Light.xml` plus the built-in default theme [BL3] | `Inter.woff2` and `DejaVuSansMono.woff2` are bundled; that Inter is the UI font and DejaVu the mono font is [INFERENCE] [BL2]. Base 11 pt, not px [BL6] | Widget unit 20 px [BL1] | Own icon set, 801 SVG files; licence Insufficient data [BL7] | OS: Insufficient data. User themes: yes, saved as XML in the presets folder [BL5] |

## 3. Closed apps with first-party design write-ups

These are not source reads. They show what the vendor chose to say. Values are what the page states.

| App | Source and date | What it states | What it leaves out |
|---|---|---|---|
| **Linear** (Electron) | [LI] 28 Mar 2024 | App runs on Electron, same UI in a browser. Light, dark and a custom theme generator. Generator uses LCH, not HSL. Themes went from 98 variables to 3 inputs: base colour, accent, contrast. Inter Display for headings, Inter elsewhere. Redesign "reduce visual noise" and "increase the hierarchy and density of navigation elements" | No pixel sizes, no row heights, no token names |
| **Figma UI3** | [FG] 26 Jun 2024 | Resizable, collapsible panels; slim toolbar at the bottom; input backgrounds, dropdown borders, rounded corners; 200 hand-drawn icons; optional property labels | No sizes, no tokens, no fonts |
| **Slack** (desktop) | [SL1] 12 Sep 2019; [SL2] | Desktop client rewritten in React; Slack Kit component library; colour variables renamed from black and white to foreground and background; CSS variables hold RGB triplets so `rgba()` still works; setting for OS sync | No type or density values; LESS era, now 7 years old |
| **Raycast** | [RC1], [RC2] | Themes are a Pro feature and change background, text and support colours. Extension API colours "automatically adapt to the Raycast theme (light or dark)" | App tokens, fonts, sizes: Insufficient data |
| **Notion** | Insufficient data | No first-party design write-up found. Third-party "design token" extractions exist, but I did not use them as sources | |
| **Arc** | Insufficient data | No first-party design write-up found | |

## 4. Counts

All counts are over the 16 rows of section 2. Each category sums to 16.

| Question | Count | Apps |
|---|---|---|
| Shell where a file states it: Electron | 7 | VS Code, JupyterLab Desktop, GitHub Desktop, Goose, Insomnia, KittyCAD, Beekeeper |
| Shell: Tauri / native / web or server | 1 / 2 / 2 | Jan / Zed, Blender / Grafana, Home Assistant |
| Shell: Insufficient data or fork | 4 | Positron, Obsidian, ComfyUI, Logseq (Electron directory only) |
| **Component layer** | | |
| Headless primitive library | 6 | Goose (Radix), Jan (Radix), Insomnia (React Aria Components), KittyCAD (Headless UI), ComfyUI (Reka UI), Logseq (Base UI) |
| Own widgets, no library found | 6 | VS Code, Positron, GitHub Desktop, Zed, Blender, Beekeeper |
| Own widgets on a web-component kit | 2 | JupyterLab (Lumino, `@jupyter/web-components`), Home Assistant (Web Awesome fork) |
| Mixed (own plus partial react-aria and floating-ui) | 1 | Grafana |
| Insufficient data | 1 | Obsidian |
| shadcn pattern (`components.json`) | 2 | Goose, Jan |
| **Styling** | | |
| Plain CSS, SCSS or Lit CSS | 7 | VS Code, Positron, JupyterLab, GitHub Desktop, Obsidian, Beekeeper, Home Assistant |
| Tailwind | 6 | Goose, Jan, Insomnia, KittyCAD, ComfyUI, Logseq |
| CSS-in-JS | 1 | Grafana |
| No CSS (native) | 2 | Zed, Blender |
| **Token store** | | |
| CSS custom properties | 13 | all but Grafana, Zed, Blender |
| JS object / JSON / C and XML | 1 / 1 / 1 | Grafana / Zed / Blender |
| **Typeface** | | |
| OS font stack | 6 | VS Code, Positron, JupyterLab, GitHub Desktop, Insomnia, Beekeeper |
| Brand or web font first | 9 | Grafana, Goose, Jan, Zed, KittyCAD, ComfyUI, Home Assistant, Logseq, Blender |
| of which Inter | 6 | Grafana, Jan, KittyCAD, ComfyUI, Logseq, Blender |
| Insufficient data | 1 | Obsidian |
| **Base size (stated in px)** | | |
| 13 px or below | 5 | VS Code 13, Positron 13, JupyterLab 13, Insomnia 13, GitHub Desktop 12 |
| 14 px | 4 | Grafana, Jan, Home Assistant, Beekeeper |
| 16 px | 2 | Goose, Zed |
| Not a px base or Insufficient data | 5 | Obsidian (several), KittyCAD, ComfyUI, Logseq, Blender (11 pt) |
| **Control or row height** | | |
| 26 px or below | 5 | VS Code 22, Zed 22, Blender 20, GitHub Desktop 25, Beekeeper 26 |
| 32 px | 1 | Grafana (computed) |
| 36 px | 2 | Goose, Jan (computed) |
| 40 px | 1 | Home Assistant |
| Insufficient data | 7 | Positron, JupyterLab, Insomnia, KittyCAD, ComfyUI, Logseq, Obsidian |
| **Icons** | | |
| Permissive set (MIT, ISC, Apache) | 9 | Goose, Jan, Zed, Obsidian, GitHub Desktop, ComfyUI, Home Assistant, Logseq, Beekeeper |
| of which Lucide | 5 | Goose, Jan, Zed, Obsidian, ComfyUI |
| CC BY 4.0 | 3 | VS Code, Positron, Insomnia |
| IconScout Simple License | 1 | Grafana |
| Licence Insufficient data | 3 | JupyterLab, KittyCAD, Blender |
| **Themes** | | |
| Shipped count known, at least 2 | 14 of 16 | counts 2 to 18; Positron and Logseq Insufficient data |
| Follows the OS | 10 confirmed, 1 probable, 5 Insufficient data | confirmed: VS Code, JupyterLab, GitHub Desktop, Grafana, Goose, Jan, Zed, Obsidian, Insomnia, KittyCAD. Probable: Home Assistant. Unknown: Positron, ComfyUI, Logseq, Beekeeper, Blender |
| User themes | 7 yes, 1 no, 8 Insufficient data | yes: VS Code, JupyterLab, Zed, Obsidian, Insomnia, Home Assistant, Blender. No: GitHub Desktop |

## 5. What the workbench apps share that a marketing web system does not

Evidence is the table above. Points marked [INFERENCE] are my reading of it.

| Trait | Workbench evidence | Marketing-style web system |
|---|---|---|
| **Small base type** | 5 of 11 at 13 px or below, 9 of 11 at 14 px or below (section 4) | 16 px base |
| **Short controls, tight rows** | 20 to 26 px in the five apps that state it: VS Code, Zed, Blender, GitHub Desktop, Beekeeper | 36 to 48 px buttons. Goose and Jan show this shape: 36 px, and pill buttons in Jan |
| **Small radii** | JupyterLab 2 px [JL1]; GitHub Desktop 6 px [GD1]; Grafana 4, 6, 10 px [GR4]. Larger radii exist only as options (Obsidian up to 16 px, Home Assistant up to 36 px for cards) [OB5][HA2] | Large radii by default [INFERENCE] |
| **A spacing grid of 4 or 8 px plus finer steps** | Obsidian 4 px with a 2 px grid "used sparingly" [OB3]; Home Assistant 4 px [HA2]; Grafana 8 px [GR2]; Zed fixed tuples per density [ZE2] | Often 8 px and up |
| **Density as a setting, not a fixed look** | Zed three modes [ZE2]; Insomnia user font size [IN4]; Blender resolution scale [BL8]; JupyterLab separate UI and content sizes [JL1] | One density |
| **OS fonts or a neutral sans, plus a real monospace** | 6 of 16 OS stacks; the Inter apps still keep a separate mono variable | One display-style brand font |
| **Roles, not brand colours, as the token layer** | Foreground, background, border, ring in Goose [GO3]; `bg-base`, `border-subtle` in Beekeeper [BK3]; VS Code ids by surface [VS7] | Brand palette first [INFERENCE] |
| **Themes are data** | 14 of 14 known sets have 2 or more; 7 confirm user themes; Linear generates a theme from 3 inputs [LI] | Light and dark, rarely user-owned |
| **Own widgets or a headless layer, not a styled kit** | 12 of 16 are one or the other (6 headless, 6 own); 2 are own widgets on a web-component kit; Grafana is mixed; Obsidian is unknown | Styled kit |

The right-hand column describes the pattern named in the assignment (large radii, 16 px base, decorative effects). I did not sample marketing systems, so it is a reference point, not data. Decorative effects (shadows, gradients, blur) were not measured, so I make no claim on them.

## 6. Limits of this study

- Counts hold for the files I read on 2026-11-18. A missing dependency in a package file does not prove the app has no such library. Monorepos can hide dependencies (Logseq, ComfyUI, Positron).
- No app was run. No computed style, screenshot or measured pixel was read, so every size is a source value. Tailwind heights are arithmetic, marked [INFERENCE].
- Zed and Blender use their own units (GPUI pixels, points, a widget unit). Their numbers are not directly comparable with CSS px.
- VS Code corner radii and shadows were not collected. VS Code row heights beyond the explorer (for example menus, tabs) were not read.
- Grafana and KittyCAD name Inter first, but I did not check whether the font files ship in the app, so the "brand font first" count counts the declaration.
- Obsidian's core is closed. Only the documented variables are known, and the docs do not list default font families or control heights.
- Positron is a fork. I confirmed the same `style.css` base and font stacks, not the rest.
- Insufficient data stands for: Notion and Arc first-party design write-ups, Blender icon licence, JupyterLab icon licence, ComfyUI and Logseq base size, user-theme support in 8 apps, OS-follow in 5 apps. MATLAB's new desktop was not sampled because its first-party blog (linked from [ui-stack.md](ui-stack.md)) has no design values.
- Linear, Figma and Slack are vendor accounts [vendor]. The Slack post dates from 2019.
- Sample bias: apps were chosen from a list, with Electron and web-stack apps over-represented. 7 of 16 are Electron, so the table says little about native toolkits beyond Zed and Blender.

## 7. Sources

Files are on the default branch, read 2026-11-18. `blob` links open the file.

**VS Code and Positron**
- [VS1] https://github.com/microsoft/vscode/blob/main/package.json
- [VS2] https://github.com/microsoft/vscode/blob/main/src/vs/workbench/browser/media/style.css
- [VS3] https://github.com/microsoft/vscode/blob/main/src/vs/editor/common/config/fontInfo.ts
- [VS4] https://github.com/microsoft/vscode/blob/main/src/vs/workbench/contrib/files/browser/views/explorerViewer.ts
- [VS5] https://github.com/microsoft/vscode/blob/main/src/vs/workbench/services/themes/common/workbenchThemeService.ts
- [VS6] https://github.com/microsoft/vscode/tree/main/extensions/theme-defaults/themes
- [VS7] https://github.com/microsoft/vscode-docs/blob/main/api/extension-guides/webview.md
- [VS8] https://github.com/microsoft/vscode-codicons/blob/main/package.json (`"license": "CC-BY-4.0"`)
- [VS9] https://github.com/microsoft/vscode-docs/blob/main/api/extension-guides/color-theme.md
- [VS10] https://github.com/microsoft/vscode/tree/main/src/vs/base/browser/ui
- [PO1] https://github.com/posit-dev/positron/blob/main/package.json
- [PO2] https://github.com/posit-dev/positron/blob/main/src/vs/workbench/browser/media/style.css
- [PO3] https://github.com/posit-dev/positron/tree/main/src/vs/workbench/browser/positronComponents

**JupyterLab, GitHub Desktop, Grafana**
- [JL1] https://github.com/jupyterlab/jupyterlab/blob/main/packages/theme-light-extension/style/variables.css
- [JL2] https://github.com/jupyterlab/jupyterlab/blob/main/packages/ui-components/package.json
- [JL3] https://github.com/jupyterlab/jupyterlab/blob/main/packages/apputils-extension/schema/themes.json
- [JL4] https://github.com/jupyterlab/jupyterlab/tree/main/packages (theme-light, theme-dark, theme-dark-high-contrast extensions)
- [JL5] https://github.com/jupyterlab/jupyterlab/blob/main/docs/source/extension/extension_dev.md (section "Theme plugins")
- [JL6] https://github.com/jupyterlab/jupyterlab-desktop/blob/master/package.json
- [GD1] https://github.com/desktop/desktop/blob/development/app/styles/_variables.scss
- [GD2] https://github.com/desktop/desktop/blob/development/app/src/ui/lib/application-theme.ts
- [GD3] https://github.com/desktop/desktop/blob/development/app/package.json
- [GD4] https://github.com/desktop/desktop/blob/development/package.json
- [GD5] https://github.com/desktop/desktop/tree/development/app/src/ui/octicons
- [GD6] https://github.com/desktop/desktop/tree/development/app/styles/themes
- [GD7] https://github.com/primer/octicons (GitHub licence field: MIT)
- [GR1] https://github.com/grafana/grafana/blob/main/packages/grafana-data/src/themes/createTypography.ts
- [GR2] https://github.com/grafana/grafana/blob/main/packages/grafana-data/src/themes/createSpacing.ts
- [GR3] https://github.com/grafana/grafana/blob/main/packages/grafana-data/src/themes/createComponents.ts
- [GR4] https://github.com/grafana/grafana/blob/main/packages/grafana-data/src/themes/createShape.ts
- [GR5] https://github.com/grafana/grafana/blob/main/packages/grafana-ui/package.json
- [GR6] https://github.com/grafana/grafana/tree/main/packages/grafana-data/src/themes/themeDefinitions
- [GR7] https://github.com/grafana/grafana/blob/main/public/img/icons/unicons/NOTICE.txt
- [GR8] https://github.com/Iconscout/unicons/blob/master/README.md (section License)
- [GR9] https://github.com/grafana/grafana/blob/main/public/app/core/utils/ConfigProvider.tsx

**AI and API apps**
- [GO1] https://github.com/aaif-goose/goose/blob/main/ui/desktop/package.json
- [GO2] https://github.com/aaif-goose/goose/blob/main/ui/desktop/components.json
- [GO3] https://github.com/aaif-goose/goose/blob/main/ui/desktop/src/styles/main.css
- [GO4] https://github.com/aaif-goose/goose/blob/main/ui/desktop/src/theme/theme-tokens.ts
- [GO5] https://github.com/aaif-goose/goose/blob/main/ui/desktop/src/components/ui/button.tsx
- [GO6] https://github.com/aaif-goose/goose/blob/main/ui/desktop/src/contexts/ThemeContext.tsx
- [GO10] https://github.com/lucide-icons/lucide/blob/main/LICENSE (ISC); `@radix-ui/react-icons` and `react-icons` are listed in [GO1]; Radix Icons repository licence field is MIT (https://github.com/radix-ui/icons)
- [JA1] https://github.com/janhq/jan/blob/main/web-app/package.json
- [JA2] https://github.com/janhq/jan/blob/main/web-app/src/index.css
- [JA3] https://github.com/janhq/jan/blob/main/web-app/components.json
- [JA4] https://github.com/janhq/jan/blob/main/web-app/src/components/ui/button.tsx
- [JA5] https://github.com/janhq/jan/blob/main/web-app/src/hooks/useTheme.ts
- [IN1] https://github.com/Kong/insomnia/blob/develop/packages/insomnia/package.json
- [IN2] https://github.com/Kong/insomnia/blob/develop/packages/insomnia/src/ui/css/main.css
- [IN3] https://github.com/Kong/insomnia/blob/develop/packages/insomnia/src/ui/css/styles.css
- [IN4] https://github.com/Kong/insomnia/blob/develop/packages/insomnia/src/ui/hooks/use-settings-side-effects.ts
- [IN5] https://github.com/Kong/insomnia/blob/develop/packages/insomnia-data/src/models/settings.ts
- [IN6] https://github.com/Kong/insomnia/tree/develop/packages/insomnia/src/plugins/themes
- [IN7] https://github.com/FortAwesome/Font-Awesome/blob/6.x/LICENSE.txt

**Editors, canvases, home**
- [ZE1] https://github.com/zed-industries/zed/blob/main/assets/settings/default.json
- [ZE2] https://github.com/zed-industries/zed/blob/main/crates/ui/src/styles/spacing.rs
- [ZE3] https://github.com/zed-industries/zed/blob/main/crates/ui/src/components/button/button_like.rs
- [ZE4] https://github.com/zed-industries/zed/tree/main/assets/themes (`one.json`, `ayu.json`, `gruvbox.json`; schema `https://zed.dev/schema/themes/v0.2.0.json`)
- [ZE5] https://github.com/zed-industries/zed/blob/main/assets/icons/LICENSES
- [ZE6] https://github.com/zed-industries/zed/tree/main/assets/fonts
- [ZE7] https://github.com/zed-industries/zed/blob/main/docs/src/themes.md
- [OB1] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Foundations/Typography.md
- [OB2] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Foundations/Icons.md
- [OB3] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Foundations/Spacing.md
- [OB4] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Foundations/Colors.md
- [OB5] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Foundations/Radiuses.md
- [OB6] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/Components/Text%20input.md
- [OB7] https://github.com/obsidianmd/obsidian-help/blob/master/en/User%20interface/Appearance.md
- [OB8] https://github.com/obsidianmd/obsidian-help/blob/master/en/Extending%20Obsidian/Themes.md
- [OB9] https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Reference/CSS%20variables/About%20styling.md
- [OB10] https://github.com/lucide-icons/lucide/blob/main/LICENSE
- [KC1] https://github.com/KittyCAD/modeling-app/blob/main/package.json
- [KC2] https://github.com/KittyCAD/modeling-app/blob/main/tailwind.config.js
- [KC3] https://github.com/KittyCAD/modeling-app/blob/main/src/index.css
- [KC4] https://github.com/KittyCAD/modeling-app/blob/main/src/lib/theme.ts
- [KC5] https://github.com/KittyCAD/modeling-app/blob/main/packages/ui-components/package.json
- [KC6] https://github.com/KittyCAD/modeling-app/blob/main/src/components/CustomIcon.tsx
- [CF1] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/packages/design-system/README.md
- [CF2] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/packages/design-system/src/css/fonts.css
- [CF3] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/packages/design-system/src/css/theme.css
- [CF4] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/pnpm-workspace.yaml
- [CF5] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/packages/theme-core/src/builtInThemePresets.ts
- [CF6] https://github.com/Comfy-Org/ComfyUI_frontend/blob/main/packages/design-system/package.json
- [CF7] https://github.com/search?q=repo%3AComfy-Org%2FComfyUI_frontend+primevue&type=code (22 results on 2026-11-18)
- [HA1] https://github.com/home-assistant/frontend/blob/dev/src/resources/theme/typography.globals.ts
- [HA2] https://github.com/home-assistant/frontend/blob/dev/src/resources/theme/core.globals.ts
- [HA3] https://github.com/home-assistant/frontend/blob/dev/package.json
- [HA4] https://github.com/home-assistant/frontend/blob/dev/src/components/ha-button.ts
- [HA5] https://github.com/home-assistant/home-assistant.io/blob/current/source/_integrations/frontend.markdown
- [HA6] https://github.com/home-assistant/frontend/blob/dev/src/panels/profile/ha-pick-theme-row.ts
- [HA7] https://github.com/Templarian/MaterialDesign/blob/master/LICENSE
- [LS1] https://github.com/logseq/logseq/blob/master/package.json
- [LS2] https://github.com/logseq/logseq/blob/master/tailwind.config.js
- [LS3] https://github.com/logseq/logseq/blob/master/src/main/frontend/common.css
- [LS4] https://github.com/logseq/logseq/tree/master/resources/css/fonts
- [LS5] https://github.com/logseq/logseq/tree/master/src (directory `electron`)
- [LS6] https://github.com/logseq/logseq/blob/master/CODEBASE_OVERVIEW.md
- [BK1] https://github.com/beekeeper-studio/beekeeper-studio/blob/master/apps/studio/package.json
- [BK2] https://github.com/beekeeper-studio/beekeeper-studio/blob/master/apps/studio/src/assets/styles/app/_variables.scss
- [BK3] https://github.com/beekeeper-studio/beekeeper-studio/blob/master/apps/studio/src/assets/styles/tokens/semantics.scss
- [BK4] https://github.com/beekeeper-studio/beekeeper-studio/tree/master/apps/studio/public/themes
- [BK5] https://www.npmjs.com/package/material-icons (licence field Apache-2.0, npm registry)

**Blender**
- [BL1] https://github.com/blender/blender/blob/main/source/blender/windowmanager/intern/wm_window.cc (comment: "Widget unit is 20 pixels at 1X scale")
- [BL2] https://github.com/blender/blender/tree/main/release/datafiles/fonts (`Inter.woff2`, `DejaVuSansMono.woff2`)
- [BL3] https://github.com/blender/blender/blob/main/release/datafiles/userdef/userdef_default_theme.c
- [BL4] https://github.com/blender/blender/tree/main/scripts/presets/interface_theme
- [BL5] https://docs.blender.org/manual/en/latest/editors/preferences/themes.html
- [BL6] https://github.com/blender/blender/blob/main/source/blender/editors/include/UI_interface_c.hh (`UI_DEFAULT_TEXT_POINTS 11.0f`)
- [BL7] https://github.com/blender/blender/tree/main/release/datafiles/icons_svg
- [BL8] https://docs.blender.org/manual/en/latest/editors/preferences/interface.html (Resolution Scale)

**Closed apps, first party [vendor]**
- [LI] https://linear.app/now/how-we-redesigned-the-linear-ui
- [FG] https://www.figma.com/blog/behind-our-redesign-ui3/
- [SL1] https://slack.engineering/the-gradual-design-system-how-we-built-slack-kit/
- [SL2] https://slack.engineering/building-dark-mode-on-desktop/
- [RC1] https://manual.raycast.com/themes
- [RC2] https://developers.raycast.com/api-reference/user-interface/colors
