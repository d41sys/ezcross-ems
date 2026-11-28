# What a desktop design system must define that a website design system does not

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18. Every number below was read on that day from the page linked next to it. "[INFERENCE]" marks my own reasoning. "[vendor]" marks a project's claim about itself. "Insufficient data" means I looked and found no primary source. Electron docs were read from the `main` branch of `electron/electron`. The latest Electron release that day was v45.3.4, built on Chromium 156.0.8078.100 ([release list][el-releases]). Links use reference style; all targets are in "Sources".

Already covered elsewhere, so not repeated: the list of workbench UX patterns is in [ui-stack.md](ui-stack.md) section 4, library counts are in [component-app-survey.md](component-app-survey.md), and the choice of Electron is in [desktop-app-survey.md](desktop-app-survey.md). This note asks a narrower question: which rules come from the operating systems, from WCAG 2.2, and from Electron and Chromium.

## 0. Findings in one page

1. **There is no single desktop look to copy.** macOS states default text 13 pt (minimum 10 pt) ([HIG Typography][hig-type]). Windows states body 14/20 epx and a minimum of 12 px regular or 14 px semibold ([Windows typography][ms-type]). GNOME names a font (Adwaita Sans) but gives no pixel size ([GNOME typography][gn-type]). A system built for websites has one scale. A desktop system needs a per-OS profile (font, base size, density, window controls, material).
2. **Window chrome moves from the browser to the app.** Apple says "Avoid making custom window frames or controls" ([HIG Windows][hig-windows]). Microsoft specifies a 32 px title bar, 48 px with a search box ([Windows title bar][ms-title]). GNOME specifies a header bar with three alignment points ([GNOME header bars][gn-header]). Electron lets the app draw the bar, but the app must leave room for native buttons whose side differs per OS ([Electron custom title bar][el-titlebar]).
3. **Menus are an OS feature, not a component.** macOS has one system menu bar in a fixed order ([HIG Menu bar][hig-menubar]). On Windows and Linux Electron shows the menu at the top of each window ([Electron application menu][el-appmenu]). GNOME puts a primary menu in the header bar and says "Don’t nest submenus" ([GNOME menus][gn-menus]). One command registry must feed all three.
4. **Appearance should follow the OS by default.** Apple says "Avoid offering an app-specific appearance setting" ([HIG Dark Mode][hig-dark]). GNOME and Electron both describe a three-state choice (light, dark, follow system) ([GNOME UI styling][gn-style], [Electron nativeTheme][el-theme]). Forced colours (Windows high contrast) and reduced transparency need their own token sets.
5. **WCAG 2.2 supplies the hard numbers.** Text contrast 4.5:1 (3:1 for large text), UI component contrast 3:1, pointer targets 24x24 CSS px, a 2 px focus perimeter at 3:1 (AAA), and no loss of function at 200% text resize ([WCAG 2.2][wcag]). Reflow explicitly excepts toolbars and data tables, which suits a workbench.
6. **Dock panels, splitters, trees and grids need keyboard contracts.** WAI-ARIA Authoring Practices give exact keys, for example the window splitter ("F6 (Optional): Cycle through window panes") ([APG window splitter][apg-split]). WCAG 2.5.7 also requires a non-drag way to do every drag action, which affects docking and the node canvas.
7. **Materials need an opaque fallback.** Electron offers `vibrancy` (macOS) and `backgroundMaterial` (Windows 11 22H2 and up) and documents no Linux equivalent ([Electron window options][el-bwo]). Mica falls back to a solid colour under high contrast, transparency off and Battery Saver ([Mica][ms-mica]).
8. **Chromium 156 supports every CSS feature asked about.** `color-scheme`, `prefers-contrast`, `forced-colors`, container queries, OKLCH, `color-mix()` and scrollbar properties all ship well below 156 ([MDN BCD][bcd]). The exception is meaning: CSS `AccentColor` is a fixed blue in Chromium, so the OS accent must come from Electron's `systemPreferences` ([BCD note][bcd]).

## 1. Operating-system guidelines

### 1.1 Typography

| Item | macOS | Windows | GNOME | Source |
|---|---|---|---|---|
| System font | SF Pro; "macOS doesn’t support Dynamic Type" | Segoe UI Variable, weight and optical size axes | Adwaita Sans, "a custom built variant of Inter" | [HIG][hig-type], [MS][ms-type], [GNOME][gn-type] |
| Default size | 13 pt | Body 14/20 epx | Insufficient data (no number in the HIG) | same |
| Minimum size | 10 pt | 12 px regular, 14 px semibold | Insufficient data | same |
| Ramp (size/line) | Large Title 26/32, Title 1 22/26, Title 2 17/22, Title 3 15/20, Headline 13/16, Body 13/16, Callout 12/15, Subheadline 11/14, Footnote 10/13, Caption 10/13 | Caption 12/16, Body 14/20, Body large 18/24, Subtitle 20/28, Title 28/36, Title large 40/52, Display 68/92 | Named styles only: `body`, `heading`, `caption`, `title-1` to `title-4`, `large-title` | same |
| Weights | Prefer Regular, Medium, Semibold or Bold; avoid Ultralight, Thin, Light | Regular and Semibold only; no bold or italic in the ramp | "Avoid the use of italic or oblique faces" | same |
| Casing | Title-style for menu items ([HIG Menus][hig-menus]) | "Use sentence casing for all UI text, including titles" | Header capitalisation for menu items ([GNOME menus][gn-menus]) | as linked |
| Sizing rule | Use text styles | Design in effective pixels | "Don’t hard-code font styles or sizes"; use relative values | as linked |

Fluent 2 web tokens give a cross-platform ramp: `fontSizeBase100` 10 px, `Base200` 12 px, `Base300` 14 px, `Base400` 16 px, and a base font stack that falls back to `-apple-system` and `BlinkMacSystemFont` ([Fluent tokens][fl-fonts]). Electron's own defaults differ again: `defaultFontSize` 16, `defaultMonospaceFontSize` 13, `minimumFontSize` 0 ([Electron webPreferences][el-wp]).

[INFERENCE] The HIG does not say how a point maps to a CSS pixel. I assume 1 pt = 1 CSS px at 100% zoom, but Apple does not state it.

### 1.2 Control size, spacing and density

| Item | Value | Source |
|---|---|---|
| macOS control size | Default 28x28 pt, minimum 20x20 pt | [HIG Accessibility][hig-access] |
| macOS padding | "about 12 points of padding around elements that include a bezel"; about 24 points without a bezel | [HIG Accessibility][hig-access] |
| Windows touch target | 7.5 mm square, "40x40 pixels on a 135 PPI display at a 1.0x scaling plateau" | [Windows targeting][ms-target] |
| Windows spacing | 8 epx between buttons; 12 epx between control and label; 12 epx between content areas; 16 epx between surface and edge text | [Windows content layout][ms-content] |
| Fluent spacing ramp | Base unit 4 px. Tokens 0, 2, 4, 6, 8, 10, 12, 16, 20, 24, 28, 32, 36, 40, 48, 52, 56 | [Fluent 2 layout][f2-layout] |
| Fluent icon-only Button | Small 24 px, medium 32 px, large 40 px wide | [Fluent Button source][fl-button] |
| Windows density | WinUI 3 has "only two density levels: default and compact". Compact is recommended for "Productivity or data-entry apps (tables, forms, settings)" | [Compact sizing][ms-compact] |
| Windows compact values | TextBox min height 24, ComboBox min height 24, TreeView item 24, ListView item 32 (default ListView item is 40) | [Compact.xaml][ms-compactxaml], [default 40][ms-listitem] |
| GNOME toolbar | Libadwaita `.toolbar` "ensures 6px margins and spacing between widgets" | [Libadwaita style classes][adw-style] |
| GNOME icons | 16x16 px symbolic SVGs, 2 px strokes | [GNOME UI icons][gn-icons] |
| Corner radius (Windows) | 8 px for windows, flyouts and dialogs; 4 px for in-page controls; 0 when snapped or maximised | [Windows geometry][ms-geom] |

macOS sidebar rows come in small, medium and large sizes that "people can also change" in General settings ([HIG Sidebars][hig-sidebars]). The HIG states no toolbar height. Insufficient data for a macOS toolbar pixel value.

### 1.3 Windows, title bar, toolbar, sidebar

| Topic | Rule | Source |
|---|---|---|
| macOS custom chrome | "Avoid making custom window frames or controls, and don’t try to replicate the system-provided appearance." | [HIG Windows][hig-windows] |
| macOS window states | Main, key, inactive. "inactive windows don’t use vibrancy" | [HIG Windows][hig-windows] |
| macOS bottom edge | "Avoid putting critical information or actions in a bottom bar"; same for the bottom of a sidebar | [HIG Windows][hig-windows], [HIG Sidebars][hig-sidebars] |
| macOS toolbar | The system adds the overflow menu; "Don’t add an overflow menu manually". Customisable toolbars are encouraged for long-use apps | [HIG Toolbars][hig-toolbars] |
| macOS sidebar | "no more than two levels of hierarchy"; allow hiding; sidebar icons follow the system accent colour | [HIG Sidebars][hig-sidebars] |
| macOS windows | Open new windows only when it helps; "Provide a Window menu even if your app has only one window" | [HIG Windows][hig-windows], [HIG Menu bar][hig-menubar] |
| Windows title bar | Height 32 px (48 px with a search box or person picture). Icon 16x16 px, 16 px from the edge. Title uses caption style. Empty space is draggable. Right-click shows the system window menu. Double-click toggles maximise. Elements go semi-transparent when inactive | [Windows title bar][ms-title] |
| Windows caption buttons | Minimise E921, maximise E922, restore E923, close E8BB (Segoe Fluent Icons); full-bleed backplates; states rest, hover, pressed, active, inactive | [Windows title bar][ms-title] |
| GNOME header bar | Start: main actions. Centre: title or view switcher. End: menus. "Always ensure that there is some blank space in the header bar to allow it to be dragged." Controls need tooltips | [GNOME header bars][gn-header] |
| GNOME adaptive | Smallest desktop size 1024x600 px, phones 360x294 px. "Windows that are sub-divided into numerous small panes or panels are hard to make adaptive." Use a maximum width for large windows | [GNOME adaptive][gn-adapt] |

### 1.4 Menus and keyboard

| Topic | macOS | Windows | GNOME | Source |
|---|---|---|---|---|
| Where the menu lives | System menu bar, order: app name, File, Edit, Format, View, app-specific, Window, Help | Top of each window (Electron) | Primary menu button in the header bar, at the end, "open-menu-symbolic" icon | [HIG][hig-menubar], [Electron][el-appmenu], [GNOME][gn-menus] |
| Item rules | Keep items visible, disable instead of hide; ellipsis when more input is needed; submenus one level; "about five items" is the point to split | Alt access keys via `&` in Electron | 3 to 12 items per menu, 3 to 6 per submenu, no nesting, every item has an access key | [HIG Menus][hig-menus], [Electron Menu][el-menu], [GNOME][gn-menus] |
| Quit and settings | App menu has About (name 16 characters or fewer), Settings… , Quit. Cmd-Comma opens settings | Insufficient data (not read) | Primary menu holds Preferences, Keyboard Shortcuts, Help, About; "shouldn’t include menu items for Close or Quit" | [HIG][hig-menubar], [HIG keys][hig-keys], [GNOME][gn-menus] |
| Modifier | Command; Cmd-Z undo, Shift-Cmd-Z redo, Cmd-W close window, Cmd-Q quit | Control | Ctrl plus letter; Shift+Ctrl reverses or extends; "Do not use Alt for shortcut keys"; Super is reserved | [HIG keys][hig-keys], [GNOME keyboard][gn-keys] |
| Policy | "don’t repurpose standard keyboard shortcuts" | Insufficient data | "every action should also be possible with the keyboard"; F10 opens the primary menu; Shift+F10 opens the context menu | as linked |

### 1.5 Colour, dark mode, accent, materials

| Topic | Rule | Source |
|---|---|---|
| Dark mode setting | macOS: "Avoid offering an app-specific appearance setting." GNOME: a per-app preference is "primarily useful for text editing apps, or apps which users use for long periods", with "light, dark, and follow system preference" | [HIG Dark Mode][hig-dark], [GNOME UI styling][gn-style] |
| Contrast (Apple) | "no lower than 4.5:1"; "strive for a contrast ratio of 7:1, especially in small text"; test with Increase Contrast and Reduce Transparency, separately and together | [HIG Dark Mode][hig-dark] |
| Semantic colours | macOS defines about 35 dynamic colours (label, separator, control accent, keyboard focus indicator colour, selected content background, unemphasised selection for non-key windows) | [HIG Color][hig-color] |
| Accent colour | macOS 11 and later: the system applies the user's accent over the app's own accent unless the setting is "multicolor"; fixed-colour sidebar icons are the exception | [HIG Color][hig-color] |
| Materials | macOS has purpose-named materials and two blending modes (behind window, within window). Windows Mica is "opaque", for "long-lived windows"; solid fallback when transparency is off, Battery Saver is on, or high contrast is active | [HIG Materials][hig-materials], [Mica][ms-mica] |
| Windows high contrast | Title bar "should adjust when users switch to high contrast themes"; use `SystemColors` | [Windows title bar][ms-title] |
| GNOME high contrast | Test with high-contrast mode; "use existing style classes and color variables" so they adapt to light, dark and high contrast | [GNOME UI styling][gn-style] |
| Text contrast (Fluent) | Standard text 4.5:1; large text (above 18.5 px bold or 24 px regular) 3:1 | [Fluent 2 typography][f2-type] |

## 2. WCAG 2.2 numbers a design system must encode

WCAG 2.2 is a W3C Recommendation dated 12 December 2024 ([WCAG 2.2][wcag]). Quotes below are from the criteria text.

| SC | Level | Number or behaviour | What it fixes in the system |
|---|---|---|---|
| [1.4.3 Contrast (Minimum)][wcag-143] | AA | Text 4.5:1; large text 3:1; inactive components exempt | Every text token pair in light, dark and high contrast |
| [1.4.11 Non-text Contrast][wcag-1411] | AA | 3:1 against adjacent colours for UI component boundaries, states and meaningful graphics | Input borders, focus ring, chart marks, canvas node borders |
| [2.5.8 Target Size (Minimum)][wcag-258] | AA | "at least 24 by 24 CSS pixels"; smaller targets pass if a 24 px circle on each does not meet another target | Compact density floor: toolbar icon buttons, tree rows, table cell controls |
| [2.4.7 Focus Visible][wcag-247] | AA | A visible keyboard focus mode exists | Focus style for every interactive token |
| [2.4.11 Focus Not Obscured (Minimum)][wcag-2411] | AA | Focused item not "entirely hidden" by author content; user-movable content counts only at its initial position | Sticky toolbars, docked panels, floating panels over scrolled content |
| [2.4.13 Focus Appearance][wcag-2413] | AAA | Indicator area at least a 2 CSS px perimeter of the component; 3:1 between focused and unfocused pixels | Target for the ring: 2 px at 3:1 |
| [1.4.10 Reflow][wcag-1410] | AA | 320 CSS px wide with no two-way scroll; exception for "data tables", "toolbars", diagrams | Panels may scroll in two directions where the task needs it |
| [1.4.4 Resize Text][wcag-144] | AA | Text resizes to 200% without loss of function | Layouts built on rem or a scale factor, not fixed pixel heights |
| [1.4.12 Text Spacing][wcag-1412] | AA | Line height 1.5, paragraph spacing 2, letter spacing 0.12, word spacing 0.16 (times font size) must not break content | Fixed-height rows, truncating tab titles, dense tables |
| [2.5.7 Dragging Movements][wcag-257] | AA | Every drag function also works "by a single pointer without dragging" | Dock re-ordering, splitter drag, node-canvas connect and move need a click or keyboard path |
| [1.4.13 Content on Hover or Focus][wcag-1413] | AA | Dismissible, hoverable, persistent | Tooltips, hover cards, sub-menus |
| [2.1.1 Keyboard][wcag-211], [2.1.2 No Keyboard Trap][wcag-212] | A | All functions by keyboard; focus can leave every component | Canvas, chart and code editor widgets |

[INFERENCE] 1.4.10 and 1.4.4 were written for web pages. A desktop window is not a viewport, so the practical test is "app zoom to 200% and 400%". Electron's zoom factor supports that (section 4).

## 3. WAI-ARIA Authoring Practices patterns for a workbench

The APG pages list keys that are "recommended" or "optional". I list the required keys and mark optional ones. Pages read on 2026-11-18.

| Pattern | Required keyboard behaviour | Source |
|---|---|---|
| Tree view | Right Arrow opens a closed node, else moves to first child. Left Arrow closes an open node, else moves to parent. Up, Down, Home, End move focus. Enter activates. Type-ahead recommended. Multi-select: Space toggles; Shift+Arrow, Ctrl+A optional | [APG tree view][apg-tree] |
| Tabs | Tab moves into the tab list, onto the active tab. Left and Right Arrow move between tabs with wrap. Space or Enter activates if not automatic. Home and End optional. Delete optional for closable tabs. Activate on focus is recommended when panels load without latency | [APG tabs][apg-tabs] |
| Menu bar and menu | Tab and Shift+Tab leave the menu bar; they do not move among items. Enter or Down Arrow opens a submenu on the first item. Left and Right Arrow move across the bar or in and out of submenus. Esc closes | [APG menubar][apg-menubar], [menu button][apg-menubutton] |
| Toolbar | One tab stop. Left and Right Arrow move between controls (Up and Down if vertical). Home and End optional. A documented shortcut to jump into the toolbar is recommended | [APG toolbar][apg-toolbar] |
| Grid | Arrow keys move one cell; Page Up and Page Down move by an author-chosen row count; Home and End move within the row; Ctrl+Home and Ctrl+End go to the first and last cell. Selection: Ctrl+Space column, Shift+Space row, Ctrl+A all | [APG grid][apg-grid] |
| Window splitter | Arrow keys move the splitter. Enter collapses and restores the primary pane. Home and End optional. "F6 (Optional): Cycle through window panes" | [APG window splitter][apg-split] |
| Modal dialog | Focus moves into the dialog on open. Tab and Shift+Tab wrap inside. Esc closes. Focus returns to the invoking element. A visible close or cancel button is "strongly recommended" | [APG dialog][apg-dialog] |
| Combobox | Down Arrow moves into the popup. Esc dismisses it. Enter accepts a suggestion. Alt+Down and Alt+Up open and close (optional). Do not capture the platform's text-editing keys | [APG combobox][apg-combobox] |

[INFERENCE] A command palette is a combobox with a listbox popup under this pattern. The command registry in [ui-stack.md](ui-stack.md) section 4 can feed it.

## 4. Electron APIs the design system has to account for

Platform tags are copied from the Electron docs. Version: docs on `main`; the matching release is v45.x ([release list][el-releases]).

| Area | API and behaviour | Platform | Source |
|---|---|---|---|
| Title bar style | `titleBarStyle`: `default`, `hidden`, `hiddenInset`, `customButtonsOnHover` (experimental). `hidden` keeps traffic lights top left on macOS; on Windows and Linux it shows no buttons unless `titleBarOverlay` is set | all, with per-value tags | [Window options][el-bwo], [Custom title bar][el-titlebar] |
| Overlay | `titleBarOverlay: true` or `{ color, symbolColor, height }`. `height` is an integer; default is "system height". `color` and `symbolColor` accept `rgba()`, `hsla()`, `#RRGGBBAA`. `win.setTitleBarOverlay()` updates it; on Linux `symbolColor` is auto-computed for contrast if not set | Windows, Linux (colour); height all | [Custom title bar][el-titlebar], [BrowserWindow][el-bw] |
| Safe area | Buttons "can appear on the right or left side of the frame (or both) depending on RTL and the user's settings". Use `env(titlebar-area-x, 0px)` and `env(titlebar-area-width, 100%)` | all | [Custom title bar][el-titlebar], [WCO explainer][wco] |
| Traffic lights | `trafficLightPosition` `{x, y}`; `win.setWindowButtonPosition()`; `win.setWindowButtonVisibility()` | macOS | [Window options][el-bwo], [Custom title bar][el-titlebar] |
| Drag regions | `app-region: drag` and `no-drag`. Drag areas "ignore all pointer events", so controls inside need `no-drag`. Disable text selection there. "never use a custom context menu on draggable areas" | all | [Custom window interactions][el-interact] |
| Frameless and transparent | `frame: false`; `roundedCorners` has no effect before Windows 11 build 22000; `thickFrame: false` removes shadow and resizing; transparent windows "are not resizable" and are not transparent with DevTools open; on Wayland frameless windows get GTK shadows unless `hasShadow: false` | per option | [Window options][el-bwo], [Custom window styles][el-styles] |
| Application menu | One per app. macOS: system menu bar. Windows and Linux: top of each window. `Menu.setApplicationMenu(null)` removes it on Windows and Linux. `&` in a top-level label makes an Alt accelerator. Linux menu bar uses GTK colours | all | [Application menu][el-appmenu], [Menu][el-menu] |
| Menu roles | Use `role` for standard items (`copy`, `windowMenu`, `zoomIn`, ...). On macOS "`label` and `accelerator` are the only options that will affect the menu item" when a role is set | all | [Menus][el-menus] |
| Menu highlight | `Menu.setHighlightColors({light, dark})`; not applied in high contrast or forced colours | Windows | [Menu][el-menu] |
| Context menu | Shift+F10 is named as a Windows trigger; macOS Writing Tools items need the frame passed in `popup` | all | [Context menu][el-ctx], [Menu][el-menu] |
| Accelerators | `CommandOrControl` = Cmd on macOS, Ctrl elsewhere. Use `Alt`, not `Option`. `Super` is the Windows key on Windows and Linux | all | [Keyboard shortcuts][el-keys] |
| Dark mode | `nativeTheme.themeSource` is `system`, `light` or `dark` and drives `prefers-color-scheme`. `shouldUseDarkColors` says what to render. Docs describe "Follow OS, Dark, Light" as the standard state machine | all | [nativeTheme][el-theme] |
| Contrast and transparency | `shouldUseHighContrastColors`; `inForcedColorsMode` ("Windows high contrast is the only system setting that triggers forced colors mode"); `prefersReducedTransparency`; `shouldDifferentiateWithoutColor` | macOS and Windows; Windows; all; macOS | [nativeTheme][el-theme] |
| Accent colour | `systemPreferences.getAccentColor()` returns RGBA hex. Event `accent-color-changed` is tagged Windows and Linux. `getColor()` reads system colours. `win.setAccentColor()` sets the active-window border | getAccentColor all; event Windows, Linux; getColor Windows, macOS; setAccentColor Windows | [systemPreferences][el-sys], [BrowserWindow][el-bw] |
| Reduced motion | `systemPreferences.getAnimationSettings()` returns `prefersReducedMotion`, `shouldRenderRichAnimation`, `scrollAnimationsEnabledBySystem` | all | [systemPreferences][el-sys] |
| Materials | `vibrancy` values: `sidebar`, `header`, `titlebar`, `menu`, `popover`, `sheet`, `window`, `hud`, `under-window`, and more; `visualEffectState` `followWindow`, `active`, `inactive`. `backgroundMaterial`: `auto`, `none`, `mica`, `acrylic`, `tabbed`; "only supported on Windows 11 22H2 and up" | macOS; Windows | [Window options][el-bwo], [BrowserWindow][el-bw] |
| Zoom | `contents.setZoomFactor()` clamps to 0.25 to 5.0; `webPreferences.zoomFactor` default 1.0; menu roles `zoomIn` and `zoomOut` step 10%; zoom is per origin by default | all | [WebContents][el-wc], [Menus][el-menus], [webPreferences][el-wp] |
| Multiple windows | `parent` and `modal` ("only works when the window is a child window"); `tabbingIdentifier` for native tabs; `windowStatePersistence` with a unique `name` (experimental) | macOS for tabs; all | [Window options][el-bwo], [Window state][el-wsp] |
| Assistive tech | Electron turns accessibility on when it detects a screen reader; `app.setAccessibilitySupportEnabled()` is the manual switch | macOS, Windows | [Accessibility][el-a11y] |
| Per-OS font rendering | Insufficient data. I searched the Electron docs for subpixel, antialias and font smoothing and found no page on it | n/a | [Electron docs search][el-docs] |

## 5. Chromium features for following the system

Chromium support comes from MDN browser-compat-data v8.1.9 ([BCD][bcd]). Electron 45 ships Chromium 156, so every "Chrome" version below is older than the runtime.

| Feature | Chrome since | Use in the system | Source |
|---|---|---|---|
| `color-scheme` | 81 | Opt in to `light dark` so scrollbars, form controls and the canvas colour match | [MDN][mdn-cs] |
| `prefers-color-scheme` | 76 | Follows `nativeTheme.themeSource` in Electron | [MDN][mdn-pcs], [nativeTheme][el-theme] |
| `light-dark()` | 123 | One token, two values | [MDN][mdn-ld] |
| `prefers-contrast` | 96 | Values `no-preference`, `more`, `less`, `custom` | [MDN][mdn-pc] |
| `forced-colors` | 89 | `active` when a forced palette is on; colours come from system colour keywords. Pair with `forced-color-adjust` (89) | [MDN][mdn-fc] |
| `prefers-reduced-motion` | 74 | Tie to `getAnimationSettings()` as a cross-check | [MDN][mdn-prm] |
| `prefers-reduced-transparency` | 118 | MDN lists Windows "Transparency effects" and macOS "Reduce transparency"; BCD marks it experimental | [MDN][mdn-prt] |
| `system-ui` font keyword | 56 | "the default user interface font on a given platform". MDN warns it may render poorly for some CJK defaults and is not for long text. In Chromium on Windows `SystemFontFamily()` returns the menu font family ([source][cr-win-font]). Resolved names on macOS and Linux: Insufficient data | [MDN][mdn-ff] |
| System colour keywords | 1 (`ButtonBorder` 101, `Mark` 102) | Palette in forced-colours mode | [MDN][mdn-sc] |
| `AccentColor`, `AccentColorText` | 149 | BCD note: "a fixed value (blue) unless used within installed web apps". Do not rely on it for the OS accent | [MDN][mdn-sc], [BCD][bcd] |
| `accent-color` property | 93 | Tints native form controls only | [MDN][mdn-accent] |
| `font-variant-numeric: tabular-nums` | 52 | Aligned digits in tables, axes, kW and kWh columns | [MDN][mdn-num] |
| `scrollbar-width` | 121 | `thin` saves space; MDN says avoid `none` for accessibility. Non-`auto` disables `::-webkit-scrollbar-*` | [MDN][mdn-sbw] |
| `scrollbar-color` | 121 | Per-theme thumb and track colours | [MDN][mdn-sbc] |
| `scrollbar-gutter` | 94 | `stable` stops layout shift when a classic scrollbar appears | [MDN][mdn-sbg] |
| Container queries (`@container`) | 105 | Size components by dock-panel width, not window width | [MDN][mdn-cq] |
| `oklch()` and `color-mix()` | 111 | Derive hover, pressed and tinted-surface colours from one accent | [MDN][mdn-oklch], [MDN][mdn-mix] |
| `env(titlebar-area-*)`, Window Controls Overlay | env 93, API 105 | Title bar safe area; desktop only | [BCD][bcd], [Electron][el-titlebar] |
| `app-region` | BCD lists `-webkit-app-region` from 24 | Drag regions; desktop only. Electron docs use the unprefixed name | [BCD][bcd], [Electron][el-interact] |

[INFERENCE] Because the same UI also runs in a browser, `env(titlebar-area-*)`, `app-region` and any `window.electron` bridge must sit behind a single "shell" token layer with a browser default.

## 6. Where the three operating systems disagree

| Topic | macOS | Windows | GNOME or Linux | What Electron offers |
|---|---|---|---|---|
| Window button side | Left (traffic lights) | Right (caption buttons) | User setting, either side | Native buttons plus `env(titlebar-area-*)` ([Electron][el-titlebar]) |
| Who draws the title bar | "Avoid making custom window frames" | Spec for a custom bar: 32 px | Header bar with its own widgets | `titleBarStyle: 'hidden'` plus `titleBarOverlay` |
| Menu placement | System menu bar | In window | Primary menu in header bar | One `Menu`; shown per OS ([Electron][el-appmenu]); `null` to build your own |
| Menu text case | Title style | Sentence case | Header capitalisation | App-owned labels; no automatic conversion |
| Per-app theme switch | Avoid | Insufficient data | Optional, three states | `themeSource` ([Electron][el-theme]) |
| Quit in menu | In the app menu | Insufficient data | Not in the primary menu | `role: 'quit'`; per-OS menu templates ([Electron][el-appmenu]) |
| Shortcut modifier | Cmd | Ctrl | Ctrl; Alt reserved for access keys | `CommandOrControl` ([Electron][el-keys]) |
| Base size | 13 pt | 14 epx | No number | `webPreferences` fonts (default 16) |
| Material | Vibrancy | Mica, Acrylic, tabbed | None documented in Electron | `vibrancy`, `backgroundMaterial` ([Electron][el-bwo]) |
| Density | System sidebar sizes | Default and compact | Adaptive, not density | None; app-owned tokens |
| Panels | Windows plus panels, inspectors | Tabs in title bar allowed | "hard to make adaptive" | None; app-owned dock |

What Electron's docs say to do: branch on platform for the title bar and menu template, use `CommandOrControl` for accelerators, use roles for standard items, and read the system through `nativeTheme` and `systemPreferences`. [INFERENCE] The design system should hold a small platform profile object (window controls side, title bar height, base size, density, material, menu placement) filled at startup from `process.platform` and these APIs. Components should read the profile through tokens, not branch on platform themselves.

## 7. Checklist (ordered by how much it changes a website design system)

| # | Rule | Number or behaviour | Source | Applies to |
|---|---|---|---|---|
| 1 | Own the window chrome | Windows title bar 32 px (48 px with search); icon 16x16; drag empty space; use `env(titlebar-area-x/width)` | [MS title bar][ms-title], [Electron][el-titlebar] | all |
| 2 | Leave room for native buttons on the correct side | Left on macOS; right on Windows; either on Linux | [Electron][el-titlebar], [HIG Windows][hig-windows] | all |
| 3 | Mark drag and no-drag regions | `app-region: drag`; controls inside use `no-drag`; no custom context menu there | [Electron][el-interact] | all |
| 4 | Build menus from one command registry | macOS bar order App, File, Edit, Format, View, custom, Window, Help; Windows and Linux per window; GNOME primary menu 3 to 12 items | [HIG][hig-menubar], [Electron][el-appmenu], [GNOME][gn-menus] | all |
| 5 | Follow the OS appearance by default | `themeSource` default `system`; optional 3-state override | [Electron][el-theme], [GNOME][gn-style], [HIG][hig-dark] | all |
| 6 | Per-OS type profile | macOS 13 pt, min 10; Windows 14/20 epx, min 12 regular; use `system-ui` first | [HIG][hig-type], [MS][ms-type], [MDN][mdn-ff] | all |
| 7 | Two density tokens | Compact: input 24, list row 32, tree row 24; default list row 40; floor 24x24 px | [Compact.xaml][ms-compactxaml], [WCAG 2.5.8][wcag-258] | Windows; all |
| 8 | Pointer target floor | 24x24 CSS px or 24 px spacing circle; Apple default 28, min 20 | [WCAG][wcag-258], [HIG][hig-access] | all |
| 9 | Keyboard contracts per widget | Tree, tabs, toolbar, grid, splitter, menu, dialog, combobox keys as in section 3 | [APG][apg-tree] | all |
| 10 | Platform shortcut map | `CommandOrControl`; Cmd-Comma settings, Cmd-Q, Cmd-W on macOS; no Alt or Super shortcuts on GNOME | [Electron][el-keys], [HIG][hig-keys], [GNOME][gn-keys] | all |
| 11 | Focus ring | 2 px perimeter, 3:1 against unfocused; not hidden by docked panels | [WCAG 2.4.13][wcag-2413], [2.4.11][wcag-2411] | all |
| 12 | Contrast in every theme | Text 4.5:1, large 3:1, components 3:1; Apple strive 7:1 for small text | [WCAG][wcag-143], [HIG][hig-dark] | all |
| 13 | Forced colours and high contrast | `forced-colors: active`; system colours; `inForcedColorsMode`; `Menu.setHighlightColors` ignored there | [MDN][mdn-fc], [Electron][el-theme] | Windows (macOS partial) |
| 14 | Opaque fallback for materials | Mica solid when transparency off, Battery Saver or high contrast; `prefersReducedTransparency` | [Mica][ms-mica], [Electron][el-theme] | macOS, Windows |
| 15 | Material tokens per OS | `vibrancy`; `backgroundMaterial` needs Windows 11 22H2; none documented on Linux | [Electron][el-bwo] | macOS, Windows |
| 16 | Non-drag alternative for drag actions | Single-pointer or keyboard path for dock, splitter, canvas | [WCAG 2.5.7][wcag-257] | all |
| 17 | Zoom and text scaling | Works at 200% text; Electron zoom 0.25 to 5.0; menu zoom step 10%; macOS has no Dynamic Type | [WCAG 1.4.4][wcag-144], [Electron][el-wc], [HIG][hig-type] | all |
| 18 | Text spacing overrides | Line height 1.5, letter spacing 0.12, word spacing 0.16 must not break rows | [WCAG 1.4.12][wcag-1412] | all |
| 19 | Accent colour from the OS | `getAccentColor()` plus Windows and Linux change event; CSS `AccentColor` is a fixed blue | [Electron][el-sys], [BCD][bcd] | all |
| 20 | Inactive window appearance | macOS inactive windows lose vibrancy; Windows title bar elements go semi-transparent | [HIG][hig-windows], [MS][ms-title] | macOS, Windows |
| 21 | Spacing scale | Fluent base 4 px; Windows 8 epx between buttons; Apple 12 pt around bezelled controls | [Fluent 2][f2-layout], [MS][ms-content], [HIG][hig-access] | all |
| 22 | Corner radii | Windows 8 px windows and dialogs; 4 px controls; 0 when maximised | [MS geometry][ms-geom] | Windows |
| 23 | Menu and label casing | Apple title style; Microsoft sentence case; GNOME header capitalisation | [HIG][hig-menus], [MS][ms-type], [GNOME][gn-menus] | all |
| 24 | Sidebar depth and edges | At most two levels; hide control; nothing critical at the bottom edge | [HIG Sidebars][hig-sidebars], [HIG Windows][hig-windows] | macOS |
| 25 | Container-based layout | `@container` for dock panels; GNOME smallest size 1024x600; max width for wide windows | [MDN][mdn-cq], [GNOME][gn-adapt] | all |
| 26 | Tabular digits | `font-variant-numeric: tabular-nums` in tables, axes and KPIs | [MDN][mdn-num] | all |
| 27 | Scrollbar rules | `scrollbar-gutter: stable`; `scrollbar-width` not `none`; `color-scheme` sets defaults | [MDN][mdn-sbg], [MDN][mdn-sbw], [MDN][mdn-cs] | all |
| 28 | Colour authoring | OKLCH and `color-mix()` (Chrome 111), `light-dark()` (123) are safe in Electron 45 | [BCD][bcd], [MDN][mdn-oklch] | all |
| 29 | Multi-window rules | Open new windows only on request; Window menu even with one window; `parent` and `modal`; persist window state (experimental) | [HIG Windows][hig-windows], [Electron][el-bwo], [Electron][el-wsp] | macOS; all |
| 30 | Icon sizes | GNOME symbolic 16x16 with 2 px strokes; Windows caption glyph codes E921 to E8BB | [GNOME][gn-icons], [MS title bar][ms-title] | Linux, Windows |

## Limits of this study

- I did not run Electron. All behaviour comes from docs on the `main` branch, not from tests on v45.3.4 on each OS.
- GNOME gives no pixel base size and no control heights. KDE and other Linux desktops were not studied. Linux title-bar numbers: Insufficient data.
- Apple does not state how a point maps to a CSS pixel, and gives no toolbar height. Fluent's web type ramp is an image on its site, so I used the Fluent UI token source instead.
- I did not read Microsoft's menu bar or keyboard pages, so some Windows cells say "Insufficient data".
- The resolved `system-ui` family on macOS and Linux has no primary doc I could find. I only read the Windows branch of Chromium's `SystemFontFamily()`.
- The `AccentColor` behaviour comes from a note in MDN browser-compat-data, not from a Chromium test.
- APG patterns are guidance, not a standard, and the pages themselves mark many keys as optional.
- I did not test any behaviour with screen readers.

## Sources

[hig-type]: https://developer.apple.com/design/human-interface-guidelines/typography
[hig-windows]: https://developer.apple.com/design/human-interface-guidelines/windows
[hig-toolbars]: https://developer.apple.com/design/human-interface-guidelines/toolbars
[hig-sidebars]: https://developer.apple.com/design/human-interface-guidelines/sidebars
[hig-menubar]: https://developer.apple.com/design/human-interface-guidelines/the-menu-bar
[hig-menus]: https://developer.apple.com/design/human-interface-guidelines/menus
[hig-keys]: https://developer.apple.com/design/human-interface-guidelines/keyboards
[hig-color]: https://developer.apple.com/design/human-interface-guidelines/color
[hig-dark]: https://developer.apple.com/design/human-interface-guidelines/dark-mode
[hig-materials]: https://developer.apple.com/design/human-interface-guidelines/materials
[hig-access]: https://developer.apple.com/design/human-interface-guidelines/accessibility
[ms-type]: https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/typography
[ms-title]: https://learn.microsoft.com/en-us/windows/apps/design/basics/titlebar-design
[ms-mica]: https://learn.microsoft.com/en-us/windows/apps/design/style/mica
[ms-geom]: https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/geometry
[ms-content]: https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics
[ms-target]: https://learn.microsoft.com/en-us/windows/apps/develop/input/guidelines-for-targeting
[ms-compact]: https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/compact-sizing
[ms-compactxaml]: https://github.com/microsoft/microsoft-ui-xaml/blob/main/controls/dev/dll/DensityStyles/Compact.xaml
[ms-listitem]: https://github.com/microsoft/microsoft-ui-xaml/blob/main/controls/dev/CommonStyles/Common_themeresources_any.xaml
[f2-type]: https://fluent2.microsoft.design/typography
[f2-layout]: https://fluent2.microsoft.design/layout
[fl-fonts]: https://github.com/microsoft/fluentui/blob/master/packages/tokens/src/global/fonts.ts
[fl-button]: https://github.com/microsoft/fluentui/blob/master/packages/react-components/react-button/library/src/components/Button/useButtonStyles.styles.ts
[gn-header]: https://developer.gnome.org/hig/patterns/containers/header-bars.html
[gn-type]: https://developer.gnome.org/hig/guidelines/typography.html
[gn-adapt]: https://developer.gnome.org/hig/guidelines/adaptive.html
[gn-keys]: https://developer.gnome.org/hig/guidelines/keyboard.html
[gn-menus]: https://developer.gnome.org/hig/patterns/controls/menus.html
[gn-style]: https://developer.gnome.org/hig/guidelines/ui-styling.html
[gn-icons]: https://developer.gnome.org/hig/guidelines/ui-icons.html
[adw-style]: https://gnome.pages.gitlab.gnome.org/libadwaita/doc/main/style-classes.html
[wcag]: https://www.w3.org/TR/WCAG22/
[wcag-143]: https://www.w3.org/TR/WCAG22/#contrast-minimum
[wcag-1411]: https://www.w3.org/TR/WCAG22/#non-text-contrast
[wcag-258]: https://www.w3.org/TR/WCAG22/#target-size-minimum
[wcag-247]: https://www.w3.org/TR/WCAG22/#focus-visible
[wcag-2411]: https://www.w3.org/TR/WCAG22/#focus-not-obscured-minimum
[wcag-2413]: https://www.w3.org/TR/WCAG22/#focus-appearance
[wcag-1410]: https://www.w3.org/TR/WCAG22/#reflow
[wcag-144]: https://www.w3.org/TR/WCAG22/#resize-text
[wcag-1412]: https://www.w3.org/TR/WCAG22/#text-spacing
[wcag-257]: https://www.w3.org/TR/WCAG22/#dragging-movements
[wcag-1413]: https://www.w3.org/TR/WCAG22/#content-on-hover-or-focus
[wcag-211]: https://www.w3.org/TR/WCAG22/#keyboard
[wcag-212]: https://www.w3.org/TR/WCAG22/#no-keyboard-trap
[apg-tree]: https://www.w3.org/WAI/ARIA/apg/patterns/treeview/
[apg-tabs]: https://www.w3.org/WAI/ARIA/apg/patterns/tabs/
[apg-menubar]: https://www.w3.org/WAI/ARIA/apg/patterns/menubar/
[apg-menubutton]: https://www.w3.org/WAI/ARIA/apg/patterns/menu-button/
[apg-toolbar]: https://www.w3.org/WAI/ARIA/apg/patterns/toolbar/
[apg-grid]: https://www.w3.org/WAI/ARIA/apg/patterns/grid/
[apg-split]: https://www.w3.org/WAI/ARIA/apg/patterns/windowsplitter/
[apg-dialog]: https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/
[apg-combobox]: https://www.w3.org/WAI/ARIA/apg/patterns/combobox/
[el-releases]: https://releases.electronjs.org/releases.json
[el-titlebar]: https://www.electronjs.org/docs/latest/tutorial/custom-title-bar
[el-interact]: https://www.electronjs.org/docs/latest/tutorial/custom-window-interactions
[el-styles]: https://www.electronjs.org/docs/latest/tutorial/custom-window-styles
[el-theme]: https://www.electronjs.org/docs/latest/api/native-theme
[el-sys]: https://www.electronjs.org/docs/latest/api/system-preferences
[el-menu]: https://www.electronjs.org/docs/latest/api/menu
[el-menus]: https://www.electronjs.org/docs/latest/tutorial/menus
[el-appmenu]: https://www.electronjs.org/docs/latest/tutorial/application-menu
[el-ctx]: https://www.electronjs.org/docs/latest/tutorial/context-menu
[el-keys]: https://www.electronjs.org/docs/latest/tutorial/keyboard-shortcuts
[el-bwo]: https://www.electronjs.org/docs/latest/api/structures/base-window-options
[el-wp]: https://www.electronjs.org/docs/latest/api/structures/web-preferences
[el-wc]: https://www.electronjs.org/docs/latest/api/web-contents
[el-bw]: https://www.electronjs.org/docs/latest/api/browser-window
[el-wsp]: https://www.electronjs.org/docs/latest/tutorial/window-state-persistence
[el-a11y]: https://www.electronjs.org/docs/latest/tutorial/accessibility
[el-docs]: https://github.com/electron/electron/tree/main/docs
[wco]: https://github.com/WICG/window-controls-overlay/blob/main/explainer.md
[bcd]: https://github.com/mdn/browser-compat-data
[mdn-cs]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/color-scheme
[mdn-pcs]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@media/prefers-color-scheme
[mdn-ld]: https://developer.mozilla.org/docs/Web/CSS/Reference/Values/color_value/light-dark
[mdn-pc]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@media/prefers-contrast
[mdn-fc]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@media/forced-colors
[mdn-prm]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@media/prefers-reduced-motion
[mdn-prt]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@media/prefers-reduced-transparency
[mdn-ff]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/font-family
[mdn-sc]: https://developer.mozilla.org/docs/Web/CSS/Reference/Values/system-color
[mdn-accent]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/accent-color
[mdn-num]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/font-variant-numeric
[mdn-sbw]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/scrollbar-width
[mdn-sbc]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/scrollbar-color
[mdn-sbg]: https://developer.mozilla.org/docs/Web/CSS/Reference/Properties/scrollbar-gutter
[mdn-cq]: https://developer.mozilla.org/docs/Web/CSS/Reference/At-rules/@container
[mdn-oklch]: https://developer.mozilla.org/docs/Web/CSS/Reference/Values/color_value/oklch
[mdn-mix]: https://developer.mozilla.org/docs/Web/CSS/Reference/Values/color_value/color-mix
[cr-win-font]: https://github.com/chromium/chromium/blob/main/third_party/blink/renderer/platform/fonts/win/font_cache_skia_win.cc
