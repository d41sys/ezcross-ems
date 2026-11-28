# Building blocks for a new React design system (late 2026)

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18. Question: which building blocks exist now for a new React design system, and which fit a dense desktop workbench (docked panels, node canvas, ECharts, dense tables, command palette; Electron on macOS, Windows and Linux; same UI in a browser)?

Method. Versions and dates come from `https://registry.npmjs.org/<pkg>` and `/latest`. Weekly downloads come from `https://api.npmjs.org/downloads/point/last-week/<pkg>`. Stars, licence, last push and commit counts since 2026-05-18 come from `https://api.github.com/repos/<owner>/<repo>`. All were read on the research date. "[vendor]" marks a project's claim about itself. "[INFERENCE]" marks my reasoning. "Insufficient data" means I looked and found no primary source. Workbench UX patterns are in [ui-stack.md](ui-stack.md) section 4. Library counts across 33 frontends are in [component-app-survey.md](component-app-survey.md). Neither is repeated here.

## 0. Findings in one page

1. **Radix is active but narrow.** `radix-ui` 1.8.1 shipped 2026-10-12 and the repo had 285 commits since 2026-05-18 ([npm](https://registry.npmjs.org/radix-ui/latest), [GitHub](https://github.com/radix-ui/primitives)). It has Menubar, Context Menu and Toolbar, but no tree, table, combobox or splitter ([package list](https://github.com/radix-ui/primitives/tree/main/packages/react)). I found no roadmap or maintenance statement from the project (section 1).
2. **Base UI is stable and growing.** `@base-ui/react` reached 1.0.0 on 2025-12-11 and is at 1.9.0 (2026-10-09), with 876 commits in six months and 31.5 M weekly downloads ([Base UI releases](https://base-ui.com/llms.txt), [npm](https://registry.npmjs.org/@base-ui%2Freact/latest)). It adds Combobox, Menubar, Context Menu and Toolbar, but has no tree, table or splitter.
3. **React Aria Components has the widest workbench coverage.** It is the only headless set here with Tree, Table, a Virtualizer, drag and drop, date and time fields, and a context-menu trigger ([docs index](https://react-aria.adobe.com/llms.txt)). It lacks a Menubar and a splitter. Licence Apache-2.0.
4. **shadcn/ui is no longer Radix-only.** Its CLI takes `--base <base|radix|aria>` ([CLI docs](https://ui.shadcn.com/docs/cli.md)). Moving primitives under the same Tailwind layer is a supported path.
5. **Dense-first styled kits exist with published numbers.** Blueprint says it targets "data-dense web interfaces for desktop applications" [vendor] ([README](https://github.com/palantir/blueprint)) and has 20, 24, 30 and 40 px buttons. Primer has 24, 28 and 32 px controls. Carbon has 24 to 80 px height tokens and a condensed density. Fluent, Mantine and shadcn start at 14 to 16 px text and 32 to 36 px controls (section 2).
6. **Tokens: DTCG 2025.10 is a Final Community Group Report, not a W3C standard.** Style Dictionary 5.8.0 says it does not yet fully support it ([SD docs](https://github.com/style-dictionary/style-dictionary/blob/main/docs/src/content/docs/info/DTCG.mdx)). Primer publishes DTCG-format tokens in three tiers.
7. **Colour and chart palettes.** OKLCH works from Chromium 111, the same floor as Tailwind 4 ([MDN data](https://github.com/mdn/browser-compat-data/blob/main/css/types/color.json), [Tailwind](https://tailwindcss.com/docs/compatibility)). For many series, sources give 8 (Okabe-Ito via Wong), 12, 15 or 24 colour-blind-designed colours, 12 ColorBrewer qualitative colours, or 14 Carbon colours (section 4).
8. **Type and icons.** Inter, Geist, Plex Sans, Source Sans 3 and Roboto Flex are OFL and cover Vietnamese in the font files I tested. Atkinson Hyperlegible Next does not. Only Fluent System Icons and Codicons are drawn for 16 px. Codicons icons need attribution (CC-BY-4.0).

## 1. Headless primitive libraries

| Library | Package: version (date) | Licence | Weekly downloads | Stars | Commits since 2026-05-18 | Components |
|---|---|---|---|---|---|---|
| [Radix Primitives](https://github.com/radix-ui/primitives) | [radix-ui](https://www.npmjs.com/package/radix-ui) 1.8.1 (2026-10-12) | MIT ([README](https://github.com/radix-ui/primitives#license): "Copyright © 2022-present WorkOS") | 29.7 M (`radix-ui`); 99.5 M (`@radix-ui/react-dialog`) | 19,524 | 285 | 59 directories in `packages/react`, includes hooks and utilities |
| [Base UI](https://github.com/mui/base-ui) | [@base-ui/react](https://www.npmjs.com/package/@base-ui/react) 1.9.0 (2026-10-09) | MIT | 31.5 M | 11,453 | 876 | 37 component pages |
| [React Aria Components](https://github.com/adobe/react-spectrum) | [react-aria-components](https://www.npmjs.com/package/react-aria-components) 1.22.1 (2026-10-09) | Apache-2.0 | 9.75 M | 16,050 (shared with React Spectrum) | 406 (shared repo) | 84 top-level doc pages, includes some utilities |
| [Ark UI](https://github.com/chakra-ui/ark) | [@ark-ui/react](https://www.npmjs.com/package/@ark-ui/react) 5.40.0 (2026-10-29) | MIT | 1.49 M | 5,477 | 224 | 52 React component pages |
| [Headless UI](https://github.com/tailwindlabs/headlessui) | [@headlessui/react](https://www.npmjs.com/package/@headlessui/react) 2.2.10 (2026-04-07) | MIT | 10.0 M | 28,836 | 0 (last commit 2026-04-13) | about 15 component directories [INFERENCE] |

Notes. GitHub has no "latest release" object for Radix, so its version and date come from npm. The old name `@base-ui-components/react` (1.0.0-rc.0) still has 1.24 M weekly downloads ([npm](https://registry.npmjs.org/@base-ui-components%2Freact/latest)). Component counts are page or directory counts, not official figures.

### Workbench parts

| Part | Radix | Base UI | React Aria Components | Ark UI | Headless UI |
|---|---|---|---|---|---|
| Tree view | no | no | yes ([Tree](https://react-aria.adobe.com/Tree.md)) | yes (Tree View, `scrollToIndexFn` for virtualised trees, [changelog](https://ark-ui.com/llms-react.txt)) | no |
| Data table or grid | no | no | yes ([Table](https://react-aria.adobe.com/Table.md), column resizing) | no | no |
| Menubar | yes | yes ([docs](https://base-ui.com/react/components/menubar.md)) | no | no | no |
| Context menu | yes | yes | yes (`trigger="contextMenu"`, [Menu](https://react-aria.adobe.com/Menu.md)) | yes (Menu, [changelog](https://ark-ui.com/llms-react.txt)) | no |
| Combobox | no | yes (Combobox, Autocomplete) | yes | yes | yes |
| Toolbar | yes | yes | yes | no | no |
| Splitter | no | no | no | yes (Splitter) | no |
| Virtualised list | no | no, docs use `@tanstack/react-virtual` ([Combobox](https://base-ui.com/react/components/combobox.md)) | yes ([Virtualizer](https://react-aria.adobe.com/Virtualizer.md)) | no, docs use `@tanstack/react-virtual` | yes (Combobox `virtual` prop, [docs](https://headlessui.com/react/combobox)) |
| Drag and drop | no | no | yes ([dnd](https://react-aria.adobe.com/dnd.md)) | no | no |
| Date and time | no | no | yes (Calendar, DatePicker, TimeField) | yes (Date Picker, Date Input) | no |

"no" means the part is absent from the project's docs index or package list on 2026-11-18. The Radix intro lists "combobox" in its vision text ([intro](https://www.radix-ui.com/primitives/docs/overview/introduction)), but no combobox package exists in the repo.

### What each project says about itself

- **Radix.** The docs say the goal is "a well-funded, open-source component library" ([intro](https://www.radix-ui.com/primitives/docs/overview/introduction)). I found no roadmap or maintenance statement in the README, the intro or the [releases page](https://www.radix-ui.com/primitives/docs/overview/releases). That page lists entries on 2025-08-13, then 2026-06-06, 2026-06-30, 2026-07-06 and 2026-07-20, so the gap between the two earliest is about ten months. One account authored 76 of the latest 100 commits ([API](https://api.github.com/repos/radix-ui/primitives/commits?per_page=100)). [INFERENCE] Maintenance is concentrated in one person.
- **Base UI.** "From the creators of Radix, Material UI, and Floating UI, Base UI is an unstyled React component library", with a goal of "a complete set of open-source UI components ... in a sustainable way" [vendor] ([About](https://base-ui.com/react/overview/about.md)). 1.0.0 is dated 2025-12-11, then monthly minors to 1.9.0 ([release index](https://base-ui.com/llms.txt)). It supports React 17 and newer and Vite ([About](https://base-ui.com/react/overview/about.md)).
- **React Aria Components.** React Spectrum S2 reached "the first stable version" in v1.0 ([release note](https://react-spectrum.adobe.com/releases/v1-0-0.md)). The Aria components are the unstyled layer under it.
- **Ark UI.** Built on Zag.js state machines, one API across React, Solid, Vue and Svelte [vendor] ([README](https://github.com/chakra-ui/ark)). Roadmap is on a public board linked from the README.
- **Headless UI.** Described as "designed to integrate beautifully with Tailwind CSS" [vendor] ([README](https://github.com/tailwindlabs/headlessui)). No release since 2026-04-07.

## 2. Styled kits aimed at dense or desktop-like apps

| Kit | Package: version (date) | Licence | Weekly downloads | Stars | Commits since 2026-05-18 |
|---|---|---|---|---|---|
| [Fluent UI v9](https://github.com/microsoft/fluentui) | [@fluentui/react-components](https://www.npmjs.com/package/@fluentui/react-components) 9.75.2 (2026-11-10) | MIT for code (GitHub field reads NOASSERTION) | 621 k | 20,417 | 518 |
| [Primer React](https://github.com/primer/react) | [@primer/react](https://www.npmjs.com/package/@primer/react) 38.46.0 (2026-11-14) | MIT | 84 k | 3,938 | 502 |
| [React Spectrum S2](https://github.com/adobe/react-spectrum) | [@react-spectrum/s2](https://www.npmjs.com/package/@react-spectrum/s2) 1.8.2 (2026-10-15) | Apache-2.0 | 37 k | 16,050 (shared) | 406 (shared) |
| [Blueprint](https://github.com/palantir/blueprint) | [@blueprintjs/core](https://www.npmjs.com/package/@blueprintjs/core) 6.23.0 (2026-11-13) | Apache-2.0 | 368 k | 22,219 | 105 |
| [Carbon](https://github.com/carbon-design-system/carbon) | [@carbon/react](https://www.npmjs.com/package/@carbon/react) 1.120.0 (2026-11-04) | Apache-2.0 | 168 k | 9,629 | 850 |
| [Mantine](https://github.com/mantinedev/mantine) | [@mantine/core](https://www.npmjs.com/package/@mantine/core) 9.8.1 (2026-11-15) | MIT | 3.71 M | 31,957 | 645 |
| [Ant Design](https://github.com/ant-design/ant-design) | [antd](https://www.npmjs.com/package/antd) 6.7.1 (2026-11-16) | MIT | 5.25 M | 100,265 | 1,223 |
| [shadcn/ui](https://github.com/shadcn-ui/ui) | [shadcn](https://www.npmjs.com/package/shadcn) 4.23.0 (2026-10-27), a CLI | MIT | 18.9 M (CLI) | 128,470 | 510 |

### Density, size, theming and licence terms

| Kit | Sizes and base font (from source) | Density mode | Theming | Terms that matter |
|---|---|---|---|---|
| Fluent v9 | Base text 14 px (`fontSizeBase300`); Button text 12, 14, 16 px for small, medium, large; icon-only buttons 24, 32, 40 px wide ([tokens](https://github.com/microsoft/fluentui/blob/master/packages/tokens/src/global/fonts.ts), [Button styles](https://github.com/microsoft/fluentui/blob/master/packages/react-components/react-button/library/src/components/Button/useButtonStyles.styles.ts)) | None found; size is a per-component prop | `tokens` from `@fluentui/react-theme`, styled with Griffel | "Usage of the fonts and icons referenced in Fluent UI React is subject to the terms of the assets license agreement" ([README](https://github.com/microsoft/fluentui#licenses)). Default font is Segoe UI |
| Primer React | Control sizes 24, 28, 32, 40, 48 px; body text medium 14 px ([size tokens](https://github.com/primer/primitives/blob/main/src/tokens/functional/size/size.json5), [type tokens](https://github.com/primer/primitives/blob/main/src/tokens/functional/typography/typography.json5)). The rule text says "xsmall/small for dense UIs" | Gap and padding scales include `condensed` ([Stack](https://github.com/primer/react/blob/main/packages/react/src/Stack/Stack.tsx)) | DTCG-format tokens from `@primer/primitives` | MIT ([README](https://github.com/primer/react#license)) |
| React Spectrum S2 | Button sizes S, M, L, XL, default M; pixel values not on the page I read ([Button](https://react-spectrum.adobe.com/Button.md)) | TableView `density`: compact, regular, spacious ([TableView](https://react-spectrum.adobe.com/TableView.md)) | `style` macro: build-time CSS through a bundler plugin; Vite needs `unplugin-parcel-macros` ([setup](https://react-spectrum.adobe.com/getting-started.md)). Peer React 19 ([package.json](https://github.com/adobe/react-spectrum/blob/main/packages/%40react-spectrum/s2/package.json)) | `Provider` loads the Adobe Clean Spectrum VF font ([v0.10.0](https://react-spectrum.adobe.com/releases/v0-10-0.md)). Licence terms for that font: insufficient data |
| Blueprint | Button 20, 24, 30, 40 px; text 14 px; 4 px spacing unit; icons at 16 and 20 px ([variables](https://github.com/palantir/blueprint/blob/develop/packages/core/src/common/_variables.scss)) | No global switch found; `compact` examples exist for Card, Callout, CardList only | Sass variables | Apache-2.0. README: "optimized for building complex, data-dense web interfaces for desktop applications" [vendor] |
| Carbon | Height tokens 24, 32, 40, 48, 64, 80 px ([layout](https://github.com/carbon-design-system/carbon/blob/main/packages/styles/scss/utilities/_layout.scss)); `body-compact-01` uses type step 2, which is 14 px by the scale function [INFERENCE] ([type](https://github.com/carbon-design-system/carbon/blob/main/packages/type/scss/_scale.scss)) | Yes: `condensed` and `normal` inline padding | Sass plus CSS custom properties | Apache-2.0. Type tokens "designed to pair with IBM Plex" ([README](https://github.com/carbon-design-system/carbon#readme)); Plex is OFL |
| Mantine | Input height xs 30, sm 36 (default), md 42, lg 50, xl 60 px; font sizes 12, 14, 16, 18, 20 px ([Input CSS](https://github.com/mantinedev/mantine/blob/master/packages/%40mantine/core/src/components/Input/Input.module.css), [theme](https://github.com/mantinedev/mantine/blob/master/packages/%40mantine/core/src/core/MantineProvider/default-theme.ts)) | None found | `MantineProvider` theme object and CSS variables | MIT. 121 core components, plus `spotlight`, `dates`, `charts`, `schedule` packages ([tree](https://github.com/mantinedev/mantine/tree/master/packages/%40mantine)) |
| Ant Design | `fontSize` 14, `controlHeight` 32 ([seed](https://github.com/ant-design/ant-design/blob/master/components/theme/themes/seed.ts)) | Yes: a `compact` algorithm ([themes](https://github.com/ant-design/ant-design/tree/master/components/theme/themes)) | Token and algorithm objects via `ConfigProvider` | MIT. Has Tree, Table, Splitter, TreeSelect |
| shadcn/ui | Button `h-9` default (36 px), `sm` `h-8`, `xs` `h-6`, text `text-sm` ([button.tsx](https://github.com/shadcn-ui/ui/blob/main/apps/v4/registry/new-york-v4/ui/button.tsx)) | None found | Tailwind plus CSS variables, `components.json` ([docs](https://ui.shadcn.com/docs/components-json.md)) | MIT, copied into your repo. 59 component pages. Has Resizable, Command, Menubar, Context Menu, Data Table, Sidebar; no tree ([index](https://ui.shadcn.com/llms.txt)) |

Reading the table. [INFERENCE] The numbers show a spread: Blueprint 30 px, Primer and Ant Design 32 px, Mantine and shadcn 36 px default controls. A dense workbench would sit at 24 to 28 px for table rows and toolbars. Only Primer, Carbon, Blueprint and S2 publish an explicit size ladder that goes that low.

## 3. Design tokens

| Item | Status on 2026-11-18 |
|---|---|
| DTCG specification | Version 2025.10, "Final Community Group Report 28 October 2025". The report says it "is not a W3C Standard" ([spec](https://www.designtokens.org/tr/2025.10/format/)). The group announced the "first stable version" on 2025-10-28 and lists Figma, Penpot, Sketch, Tokens Studio, Style Dictionary and Terrazzo as supporters [vendor] ([W3C group page](https://www.w3.org/community/design-tokens/)). Colour spaces include `srgb`, `display-p3`, `oklab`, `oklch` ([colour module](https://www.designtokens.org/tr/2025.10/color/)). Repo: 2,177 stars, last push 2026-11-01 ([GitHub](https://github.com/design-tokens/community-group)) |
| Style Dictionary | [5.8.0](https://www.npmjs.com/package/style-dictionary) (2026-11-03), Apache-2.0, 3.0 M weekly. "First-class support for the DTCG format" since v4, but "the latest format 2025.10 does not have full support yet" ([docs source](https://github.com/style-dictionary/style-dictionary/blob/main/docs/src/content/docs/info/DTCG.mdx)) |
| Tailwind CSS 4 `@theme` | [4.3.5](https://www.npmjs.com/package/tailwindcss) (2026-11-06), MIT, 187.5 M weekly. Theme variables live in namespaces such as `--color-*`, `--text-*`, `--spacing-*`; `--*: initial` clears the default theme; the default palette is written in `oklch()` ([theme docs](https://github.com/tailwindlabs/tailwindcss.com/blob/main/src/docs/theme.mdx)). Browser floor: Chrome 111, Safari 16.4, Firefox 128 ([compatibility](https://tailwindcss.com/docs/compatibility)) |
| Figma variables | Variables with modes cover tokens. Plugin API and REST API support variables ([Figma guide](https://help.figma.com/hc/en-us/articles/15339657135383-Guide-to-variables-in-Figma)). The REST variables API needs a Full seat in an Enterprise org ([REST docs](https://developers.figma.com/docs/rest-api/variables/)). A native DTCG export: insufficient data on the pages I read |

### Three tiers in systems that publish tokens

| System | Primitive | Semantic | Component | Format |
|---|---|---|---|---|
| Primer | [`src/tokens/base`](https://github.com/primer/primitives/tree/main/src/tokens/base) (`color`, `motion`, `size`, `typography`) | [`functional`](https://github.com/primer/primitives/tree/main/src/tokens/functional) (`color/bgColor`, `fgColor`, `data-vis`, `size`) | [`component`](https://github.com/primer/primitives/tree/main/src/tokens/component) (`button.json5`, `card.json5`) | DTCG `$value` and `{base.size.32}` aliases. [@primer/primitives](https://www.npmjs.com/package/@primer/primitives) 11.10.0 (2026-07-30), MIT |
| Fluent | [`global`](https://github.com/microsoft/fluentui/tree/master/packages/tokens/src/global) (`colors.ts`, `fonts.ts`, `spacings.ts`) | [`alias`](https://github.com/microsoft/fluentui/tree/master/packages/tokens/src/alias) (`lightColor.ts`: `colorNeutralBackground1` is white) | No published tier found; component styles read alias tokens | TypeScript objects. [@fluentui/tokens](https://www.npmjs.com/package/@fluentui/tokens) 1.0.0-alpha.24 |
| Spectrum | [`color-palette.json`](https://github.com/adobe/spectrum-design-data/blob/main/packages/tokens/src/color-palette.json) (`blue-100` with light and dark sets) | [`semantic-color-palette.json`](https://github.com/adobe/spectrum-design-data/blob/main/packages/tokens/src/semantic-color-palette.json) (`accent-color-100` = `{blue-100}`) | One file per component, such as `button.json` | Own JSON schema (`value`, `sets`), not `$value`. [@adobe/spectrum-tokens](https://www.npmjs.com/package/@adobe/spectrum-tokens) 15.7.0 (2026-11-11), Apache-2.0. The repo was renamed `spectrum-design-data` |
| Carbon | [@carbon/colors](https://www.npmjs.com/package/@carbon/colors) 11.62.0 | [`_tokens.scss`](https://github.com/carbon-design-system/carbon/blob/main/packages/themes/scss/_tokens.scss) | [`_component-tokens.scss`](https://github.com/carbon-design-system/carbon/blob/main/packages/themes/scss/_component-tokens.scss) | Sass and CSS variables. Layout tokens in [`_layout.scss`](https://github.com/carbon-design-system/carbon/blob/main/packages/styles/scss/utilities/_layout.scss) |

[INFERENCE] Primer is the only one here whose published source already matches the DTCG draft, so it is the closest model for a DTCG source of truth. Primer's tokens also carry `$extensions` for Figma scopes, which shows how a Figma mapping can live in the same file.

## 4. Colour

- **OKLCH.** It is defined in CSS Color Module Level 4, a "Candidate Recommendation Draft" dated 2026-11-12 ([W3C API](https://api.w3.org/specifications/css-color-4/versions/latest), [spec](https://www.w3.org/TR/css-color-4/)). MDN compatibility data gives `oklch()` and `oklab()` from Chrome 111, Firefox 113 and Safari 15.4 ([data](https://github.com/mdn/browser-compat-data/blob/main/css/types/color.json)). Electron's bundled Chromium is far above 111 (Electron [45.3.4](https://www.npmjs.com/package/electron) is the npm latest) [INFERENCE].
- **Radix Colors.** [@radix-ui/colors](https://www.npmjs.com/package/@radix-ui/colors) 3.0.0 (2023-10-02), MIT, 4.8 M weekly, last push 2025-12-17 ([repo](https://github.com/radix-ui/colors)). Each scale has 12 steps with named uses: 1 app background, 3 to 5 component states, 6 to 8 borders, 9 solid, 11 low-contrast text, 12 high-contrast text ([scale guide](https://www.radix-ui.com/colors/docs/palette-composition/understanding-the-scale.md)). It is a UI palette, not a chart palette.
- **Contrast.** WCAG 2.2 asks for 4.5:1 for text ([1.4.3](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)) and 3:1 for UI components and graphics ([1.4.11](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html)). APCA: insufficient data from a primary page in this study.

### Palettes for many chart series

| Source | Distinguishable categorical colours | Notes |
|---|---|---|
| Okabe and Ito | 8 | The Okabe-Ito page shows a palette as an image and gives no count in text ([page](https://jfly.uni-koeln.de/color/)). The count of 8 comes from [Wong 2011](https://www.nature.com/articles/nmeth.1618) and Krzywinski's "8-color palette ... adapted from" it ([page](https://mk.bcgsc.ca/colorblind/palettes.mhtml)) |
| Krzywinski | 8, 12, 15 and 24 | Built for deuteranopia; all except the 8-colour set aim for even luminance in colour-blind space ([page](https://mk.bcgsc.ca/colorblind/palettes.mhtml)) |
| ColorBrewer | Qualitative: 12 (`Set3`, `Paired`), 9 (`Set1`, `Pastel1`), 8 (`Set2`, `Dark2`, `Accent`, `Pastel2`) | Read from [colorbrewer.json](https://github.com/axismaps/colorbrewer/blob/master/export/colorbrewer.json); Apache-2.0. Per-scheme colour-blind flag: insufficient data in the file |
| Carbon | 14, "applied in sequence strictly" | "Curated ... to maximize accessibility"; the page says it is work in progress ([Carbon](https://carbondesignsystem.com/data-visualization/color-palettes/)) |
| Primer | 17 hue families, each with `emphasis` and `muted` | Rule text: "ensure sufficient contrast between adjacent colors" ([data-vis.json5](https://github.com/primer/primitives/blob/main/src/tokens/functional/color/data-vis.json5)). Colour-blind testing: insufficient data |
| viridis | Continuous, not categorical | matplotlib: "a perceptually uniform colormap is the best choice" for many uses ([docs](https://matplotlib.org/stable/users/explain/colors/colormaps.html)). Use for heatmaps, not series |

Okabe and Ito give the rule: use "not only different colors but also a combination of different shapes ... line types", and label lines directly ([page](https://jfly.uni-koeln.de/color/)). [INFERENCE] An energy chart with more than 8 series should cap colour at 8 hues, then separate the rest by dash, marker or direct label, because palettes above 8 depend on small lightness differences.

## 5. Typefaces

Tabular digits and Vietnamese were measured on 2026-11-18 from the TTF files in [google/fonts](https://github.com/google/fonts/tree/main/ofl) with fontTools. Vietnamese test: 134 code points (Vietnamese letters with all tone marks, U+1EA0 to U+1EF9, plus Ă, Đ, Ĩ, Ũ, Ơ, Ư). "Default tabular" means all ten digits share one advance width without any feature.

| Font | Source version (date) | Licence | Variable axes | Tabular digits | Vietnamese | Foundry or vendor statement | Fontsource weekly |
|---|---|---|---|---|---|---|---|
| Inter | [v4.1](https://github.com/rsms/inter) (2024-11-16) | OFL-1.1 | `opsz` 14 to 32, `wght` 100 to 900 | `tnum` feature; default proportional | 0 of 134 missing | "designed for computer screens"; trade-offs "to make this typeface work really well at small sizes" ([README](https://github.com/rsms/inter#readme)) | 12.55 M ([variable](https://www.npmjs.com/package/@fontsource-variable/inter)) |
| IBM Plex Sans | [@ibm/plex-sans 1.1.0](https://github.com/IBM/plex) (2024-11-13) | OFL-1.1 | `wght` 100 to 700, `wdth` 75 to 100 | Default tabular; no `pnum` | 0 missing | Small-size guidance: insufficient data | 2.68 M ([static](https://www.npmjs.com/package/@fontsource/ibm-plex-sans)) |
| Geist | [v1.9.2](https://github.com/vercel/geist-font) (2026-11-06) | OFL-1.1 | `wght` 100 to 900 | `tnum` feature; default proportional | 0 missing | Small-size guidance: insufficient data | 4.26 M ([geist](https://www.npmjs.com/package/geist)) |
| Source Sans 3 | [3.052R](https://github.com/adobe-fonts/source-sans) (2023-04-04) | OFL-1.1 | `wght` 200 to 900 | Default tabular; `pnum` available | 0 missing | README places the family in "user interface (UI) environments" [vendor] | 0.60 M ([npm](https://www.npmjs.com/package/@fontsource/source-sans-3)) |
| Roboto Flex | [3.200](https://github.com/googlefonts/roboto-flex) (2023-06-30) | OFL-1.1 | 13 axes, `opsz` 8 to 144, `wght` 100 to 1000 | Default tabular; `pnum` available | 0 missing | README notes Google uses Roboto "at small sizes"; the `opsz` axis is the small-size control | 0.08 M ([variable](https://www.npmjs.com/package/@fontsource-variable/roboto-flex)) |
| Atkinson Hyperlegible Next | [googlefonts repo](https://github.com/googlefonts/atkinson-hyperlegible-next), archived, last push 2025-06-10 | OFL-1.1 | `wght` 200 to 800 | `tnum` feature | **96 of 134 missing**; only Ă and Đ of the sample present | "developed specifically to increase legibility for readers with low vision" ([README](https://github.com/googlefonts/atkinson-hyperlegible-next#readme)) | 0.26 M ([variable](https://www.npmjs.com/package/@fontsource-variable/atkinson-hyperlegible-next)) |
| System font (`system-ui`) | n/a | OS terms | OS decides | Insufficient data | Insufficient data | `system-ui` matches "the default user interface" of each OS ([CSS Fonts 4](https://www.w3.org/TR/css-fonts-4/)) | n/a |

| Monospace | Licence | Variable | Digits and zero | Vietnamese |
|---|---|---|---|---|
| Geist Mono ([Google Fonts file](https://github.com/google/fonts/tree/main/ofl/geistmono)) | OFL-1.1 | `wght` 100 to 900 | 600-unit digits; no `zero` feature | 0 missing |
| JetBrains Mono ([v2.304](https://github.com/JetBrains/JetBrainsMono), 2023-01-14) | OFL-1.1 | `wght` 100 to 800 | 600-unit digits; `zero` feature | 0 missing |
| IBM Plex Mono ([Google Fonts file](https://github.com/google/fonts/tree/main/ofl/ibmplexmono)) | OFL-1.1 | Static files only | 600-unit digits; `zero` feature | 0 missing (Regular file tested) |

[INFERENCE] For numeric tables, a font whose digits are tabular by default (Plex Sans, Source Sans 3, Roboto Flex) removes one CSS rule, but Inter and Geist work with `font-variant-numeric: tabular-nums`. A system-font stack changes metrics per OS, so layouts cannot be tested once for all three desktop systems.

## 6. Icon sets

| Set | Version (date) | Licence | Icon count | Grid and stroke | 16 px grid designed? |
|---|---|---|---|---|---|
| [Lucide](https://github.com/lucide-icons/lucide) | [lucide-react](https://www.npmjs.com/package/lucide-react) 1.75.0 (2026-11-18), 140 M weekly | ISC, MIT for icons derived from Feather ([LICENSE](https://github.com/lucide-icons/lucide/blob/main/LICENSE)) | 2,092 SVG files | 24 x 24, 1 px safe zone, "strokes must be 2 pixels wide", round joins ([design guide](https://lucide.dev/guide/design/icon-design-guide)) | No |
| [Phosphor](https://github.com/phosphor-icons/core) | [@phosphor-icons/react](https://www.npmjs.com/package/@phosphor-icons/react) 2.1.10 (2025-05-22), 8.0 M weekly | MIT | 1,512 icons in 6 weights (thin, light, regular, bold, fill, duotone) | `viewBox` 256 x 256, filled paths | No. Last push 2026-01-06 |
| [Tabler](https://github.com/tabler/tabler-icons) | [@tabler/icons-react](https://www.npmjs.com/package/@tabler/icons-react) 3.52.0 (2026-11-14), 5.4 M weekly | MIT | 6,545 [vendor] | "24x24 grid with a 2px stroke" ([README](https://github.com/tabler/tabler-icons#readme)) | No |
| [Fluent System Icons](https://github.com/microsoft/fluentui-system-icons) | [@fluentui/react-icons](https://www.npmjs.com/package/@fluentui/react-icons) 2.0.346 (2026-11-13), 0.87 M weekly | MIT (repo); Fluent UI README adds the assets licence for fonts and icons | 3,002 icon folders | Sizes 12, 16, 20, 24, 28, 32, 48 per icon (file names under [assets/Add/SVG](https://github.com/microsoft/fluentui-system-icons/tree/main/assets/Add/SVG)); regular and filled | **Yes** |
| [Codicons](https://github.com/microsoft/vscode-codicons) | [@vscode/codicons](https://www.npmjs.com/package/@vscode/codicons) 0.0.46-24 (2026-07-23), 0.70 M weekly | Icons CC-BY-4.0 (attribution), build code MIT | 659 SVG files | `viewBox` 0 0 16 16, filled | **Yes**, the only size |
| [Material Symbols](https://github.com/google/material-design-icons) | [material-symbols](https://www.npmjs.com/package/material-symbols) 0.49.0 (2026-11-12), 0.70 M weekly | Apache-2.0 ([Google docs](https://developers.google.com/fonts/docs/material_symbols)) | "over 2,500 icons" [vendor] | Variable font with four axes: fill, weight, grade, optical size | Optical-size range: insufficient data |

[INFERENCE] For a 24 to 28 px row height, a 16 px icon is the usual size. Lucide and Tabler would be scaled down from 24 px, which thins a 2 px stroke to 1.33 px unless the stroke is raised. Lucide supports that through its stroke props, which I did not verify here.

## 7. Docking and layout (update only)

| Library | Version (date) | Licence | Weekly | Stars | Commits since 2026-05-18 |
|---|---|---|---|---|---|
| [dockview](https://github.com/dockview/dockview) | [8.9.1](https://www.npmjs.com/package/dockview) (2026-11-17); `ui-stack.md` listed 8.9.0 | MIT in `package.json` (GitHub field NOASSERTION); core has 0 dependencies | 975 k | 3,535 | 1,239 |
| [react-resizable-panels](https://github.com/bvaughn/react-resizable-panels) | [4.24.1](https://www.npmjs.com/package/react-resizable-panels) (2026-11-18) | MIT; peers React 18 or 19 | 33.6 M | 5,483 | 127 |

## 8. Three stacks for a team of one to two engineers

| Stack | Reuses | Replaces | Main risk |
|---|---|---|---|
| **A. Keep present primitives and Tailwind; replace tokens and visual layer** | Radix via `radix-ui`, Tailwind 4, class-variance-authority, Storybook, the 75 component structures, shadcn CLI | Token source (DTCG JSON through Style Dictionary into `@theme`, OKLCH), size ladder (24, 28, 32 px), fonts, icon set, chart palette | Radix has no tree, table, combobox or splitter, so those come from other libraries; maintenance looks concentrated (section 1). The result can still look like the sister platform if only colours change |
| **B. Change headless library under the same Tailwind layer** | Tailwind 4, tokens, cva, Storybook, shadcn CLI (`--base base` or `aria`) | Radix imports in every wrapped component; React Aria Components or Base UI as the behaviour layer | API differences across all 75 components. React Aria Components covers tree, table, virtualiser, drag and drop, dates but not Menubar or splitter; Base UI covers Menubar and Combobox but not tree or table |
| **C. Adopt a dense styled kit and theme it** | React, ECharts, xyflow, TanStack libraries, dockview | The whole component and styling layer (Tailwind and shadcn wrappers go away) | The kit's look and constraints: Blueprint (Apache-2.0, desktop-dense [vendor], Sass) or Carbon (density tokens, 24 to 80 px) or Primer (DTCG tokens, 24 to 48 px). Fluent adds the assets licence for fonts and icons. Two styling systems if Tailwind stays for the canvas and charts |

No effort numbers are given because none of the sources above state one.

## Limits of this study

- No component was built or rendered. Density, size and token facts come from source files and docs, not from a running app.
- Component counts are page or directory counts and include utilities. They are not official figures.
- "no" in the workbench table means absent from the project's docs index or package list on the research date. A feature in an unreleased branch would be missed.
- I did not read Fluent, Primer, Carbon or Blueprint docs sites for a density statement. "None found" means the source files and code searches I ran returned none.
- No accessibility audit of any library. No bundle-size measurement. No check of how each library behaves inside Electron.
- Font coverage was tested on one file per family (Google Fonts copies). The foundries' own release files can differ. The foundry statements on small sizes are partial: several are "Insufficient data".
- Colour-blind safety claims for ColorBrewer and Primer were not found in the files I read.
- The Spectrum S2 font licence, Figma native token export, APCA status and Material Symbols optical-size range were not verified.
- Star counts and download numbers change daily. Downloads include CI traffic.

## Sources

Registries and APIs (all read 2026-11-18): [npm registry](https://registry.npmjs.org/), [npm downloads API](https://api.npmjs.org/downloads/point/last-week/react), [GitHub REST API](https://api.github.com/).

Headless libraries: [Radix intro](https://www.radix-ui.com/primitives/docs/overview/introduction), [Radix releases](https://www.radix-ui.com/primitives/docs/overview/releases), [Radix repo](https://github.com/radix-ui/primitives), [Base UI docs index](https://base-ui.com/llms.txt), [Base UI About](https://base-ui.com/react/overview/about.md), [React Aria docs index](https://react-aria.adobe.com/llms.txt), [React Spectrum S2 index](https://react-spectrum.adobe.com/llms.txt), [Ark UI docs](https://ark-ui.com/llms-react.txt), [Ark repo](https://github.com/chakra-ui/ark), [Headless UI repo](https://github.com/tailwindlabs/headlessui), [Headless UI Combobox](https://headlessui.com/react/combobox).

Styled kits: [Fluent UI](https://github.com/microsoft/fluentui), [Primer React](https://github.com/primer/react), [Primer primitives](https://github.com/primer/primitives), [React Spectrum](https://github.com/adobe/react-spectrum), [Blueprint](https://github.com/palantir/blueprint), [Carbon](https://github.com/carbon-design-system/carbon), [Mantine](https://github.com/mantinedev/mantine), [Ant Design](https://github.com/ant-design/ant-design), [shadcn/ui](https://github.com/shadcn-ui/ui), [shadcn CLI](https://ui.shadcn.com/docs/cli.md), [shadcn index](https://ui.shadcn.com/llms.txt).

Tokens and colour: [DTCG format 2025.10](https://www.designtokens.org/tr/2025.10/format/), [DTCG colour 2025.10](https://www.designtokens.org/tr/2025.10/color/), [W3C DTCG group](https://www.w3.org/community/design-tokens/), [Style Dictionary DTCG page](https://github.com/style-dictionary/style-dictionary/blob/main/docs/src/content/docs/info/DTCG.mdx), [Tailwind theme](https://github.com/tailwindlabs/tailwindcss.com/blob/main/src/docs/theme.mdx), [Tailwind compatibility](https://tailwindcss.com/docs/compatibility), [Figma variables guide](https://help.figma.com/hc/en-us/articles/15339657135383-Guide-to-variables-in-Figma), [Figma REST variables](https://developers.figma.com/docs/rest-api/variables/), [Spectrum design data](https://github.com/adobe/spectrum-design-data), [CSS Color 4](https://www.w3.org/TR/css-color-4/), [MDN compat data](https://github.com/mdn/browser-compat-data/blob/main/css/types/color.json), [Radix Colors](https://github.com/radix-ui/colors), [WCAG 1.4.3](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html), [WCAG 1.4.11](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html), [Okabe and Ito](https://jfly.uni-koeln.de/color/), [Wong 2011](https://www.nature.com/articles/nmeth.1618), [Krzywinski](https://mk.bcgsc.ca/colorblind/palettes.mhtml), [ColorBrewer](https://github.com/axismaps/colorbrewer), [Carbon data visualisation colours](https://carbondesignsystem.com/data-visualization/color-palettes/), [matplotlib colormaps](https://matplotlib.org/stable/users/explain/colors/colormaps.html).

Type and icons: [Inter](https://github.com/rsms/inter), [IBM Plex](https://github.com/IBM/plex), [Geist](https://github.com/vercel/geist-font), [Source Sans](https://github.com/adobe-fonts/source-sans), [Roboto Flex](https://github.com/googlefonts/roboto-flex), [Atkinson Hyperlegible Next](https://github.com/googlefonts/atkinson-hyperlegible-next), [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono), [Google Fonts files](https://github.com/google/fonts/tree/main/ofl), [CSS Fonts 4](https://www.w3.org/TR/css-fonts-4/), [Lucide](https://github.com/lucide-icons/lucide), [Phosphor](https://github.com/phosphor-icons/core), [Tabler](https://github.com/tabler/tabler-icons), [Fluent System Icons](https://github.com/microsoft/fluentui-system-icons), [Codicons](https://github.com/microsoft/vscode-codicons), [Material Symbols](https://developers.google.com/fonts/docs/material_symbols).

Layout: [dockview](https://github.com/dockview/dockview), [react-resizable-panels](https://github.com/bvaughn/react-resizable-panels).
