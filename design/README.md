# Once UI Design System

> ⚠️ **NOTE ON SOURCE MISMATCH:** The project brief described "A platform for energy management system, research, and simulation" but the attached Figma file is **"Once UI Official Design System (v3.4) (Community)"** — a generic, developer-facing design system for building web applications. This design system has been built from the Figma file as the source of truth. If this is wrong, please re-attach the correct design assets.

## What is Once UI?

Once UI is a design system that bridges the gap between product design and development. It provides scalable, sustainable brand and UI solutions for freelancers, agencies and businesses building the next generation of web applications. The system emphasises performance, responsiveness, customizability, security, and accessibility — with a token-based color system that future-proofs brand evolution.

**Voice & positioning keywords** (from the Figma brand board):
Casual not conservative · Commercial not luxurious · Organic meets geometric · Minimalistic with a touch of detail · Youthful (millennials / gen Z).

## Products represented in the Figma

The file covers ONE main product (the Once UI design system itself) across several surfaces:

| Surface            | Figma page              | What's there |
|--------------------|--------------------------|--------------|
| Marketing site     | `/Landing/Marketing-pages` | Homepage, Ads, Careers, Locations, Pricing |
| Product app        | `/Product/Platform`, `/Product/Auth`, `/Product/Resources` | Platform UI, auth, dashboards |
| Documentation site | `/Documentation` | Docs + components reference |
| Components library | `/Components/*` | Buttons, Inputs, Tags, Cards, Media, Data Display, Utility |
| Icons              | `/Icons` | ~300+ Heroicons-style outline + solid icons |
| Modules            | `/Modules` | Higher-order assemblies |
| Brand resources    | `/Resources/Brand-guidelines`, `/Resources/BrandBoard`, `/Resources/Slide-deck`, etc. |

---

## CONTENT FUNDAMENTALS

**Voice.** Plainspoken, confident, slightly technical. Sentences stay short and active. The system introduces itself the way a developer tool does — no marketing froth, no exclamation points, no emoji.

**Tone.** Professional but casual. Friendly enough to say "you", serious enough not to use contractions in product copy. Aspirational when talking about the bigger mission ("Bringing back the web as you knew it"), matter-of-fact when describing mechanics ("Once UI uses a single font, Inter with different weights.")

**Casing.** **Sentence case everywhere.** Headings, buttons, nav items, section titles — all sentence case. Only proper nouns and brand names (Once UI, Inter, Kodchasan, React) are capitalised.

**Person.** "You" for readers and users. "We" / "Our" for the brand ("Our audience is millennials and gen Z"). Never "I".

**Punctuation.** Periods at the end of sentences. Apostrophes straight or curly, consistently curly in prose. Numbered sections use the format `01 Intro`, `02 Trademark`, `03 Color` — two-digit prefix, no period, space, sentence case label.

**Emoji.** No. The Figma uses a single ❖ glyph as a component marker in labels, but emoji do not appear in UI copy.

**Unicode.** Rare. The ❖ diamond appears once as a decorative label marker. Otherwise stick to standard Latin + proper typographic punctuation (curly quotes, em dashes).

**Examples from the source:**
- > "Once UI is bridging the gap between product design and development, fostering an environment that nurtures opportunity and space for the next generation of platforms and applications."
- > "Our main product is a design system that helps freelancers, agencies and businesses develop products with better alignment between the contributing teams by offering scalable and sustainable brand- and UI solutions out of the box."
- > "Bringing back the web as you knew it. As you loved it." (hero headline)
- > "Once UI shares unique, valuable content and resources on social media. It's authentic and friendly."
- Labels: "Replace Brand Asset", "Manage different color variations of type here."
- Tag component labels: "Accent", "Brand", "Danger", "Success", "Info", "Neutral", "Warning".

---

## VISUAL FOUNDATIONS

**Overall vibe.** Dark-first, heavily geometric, high-contrast, very large type. Think editor-chrome meets modernist poster. The default theme is near-black (`rgb(10,10,10)`) with white text, electric blue accents, and pale purple secondary. Light mode exists as a full mirror but the brand "lives" in dark.

**Colors.**
- Core palette is a **4-scheme token system**: `accent` (brand blue), `brand` (purple — optional override), `neutral` (grays), plus functional schemes `danger`, `success`, `warning`, `info`.
- Every scheme has three emphasis levels — `strong`, `medium`, `weak` — paired with matching `on-background` text colors.
- **Primary accent** is `rgb(3,60,248)` — a pure electric blue. Hover shifts to `rgb(45,105,250)`. Border on accent surfaces is `rgba(90,147,252,0.5)` — a soft blue haze.
- Neutrals are a controlled stack of grays: `rgb(10,10,10)` page bg → `rgb(21,21,21)` surface → `rgb(63,63,63)` border → `rgb(149,149,149)` muted text → `rgb(210,210,210)` soft → `rgb(237,237,237)` softest → `rgb(255,255,255)`.
- No warm off-whites, no stylised creams — it's cool and neutral.

**Typography.**
- **Primary: Inter** across 95%+ of the system. Weights observed: 300 (Light), 400 (Regular), 500 (Medium), 600 (SemiBold), 700 (Bold), 900 (Black).
- **Secondary: Kodchasan** (SemiBold) — used rarely for display / accent labels.
- **Tertiary: Nunito** — shows up in a few caption slots.
- Fresh-from-the-press hierarchy skips to giants fast: body is 16–20px, headings jump to 32–80px, hero display can hit 200px. Tight negative letter-spacing on the biggest sizes.
- **No serif. No monospace in UI** (only in docs code blocks).

**Spacing.** A loose 4px scale, but the system loves **large step-ups** (40, 80, 104, 160). Marketing frames use 160px page padding; cards use 80–104px interior padding. It's airy.

**Radii.** Ramps from 5px (inputs), 12px (buttons), 16px (large inputs), 20–28px (cards), 999px (pills/tags). The button radius of 12 is a signature — neither crisp nor playfully round.

**Backgrounds.**
- Dominant: flat `rgb(10,10,10)` with `rgb(21,21,21)` cards outlined by `rgb(63,63,63)` hairlines.
- Imagery is **vibrant generative backgrounds** — diamond-gradient compositions in violets, blues, and oranges — layered with a **top-fading black gradient** (`linear-gradient(rgba(0,0,0,0), rgb(0,0,0))`) so text reads cleanly at the bottom. Never full-bleed without a protection gradient.
- **No repeating patterns, no hand-drawn textures, no photography of people.** Abstract geometry only.

**Animation.** Understated. Fades and 200ms ease-outs. No bounces, no parallax, no stagger. Hover states swap the fill color (darker accent → medium accent). No "micro-delight" spring physics.

**Hover states.** Fill color shifts (primary blue → slightly lighter hover). Borders stay the same. No scale, no shadow lift.

**Press/active states.** Deeper fill (e.g. `rgb(0,25,203)` for accent active). No scale-down.

**Focus.** 2px accent ring via box-shadow.

**Borders.** Always 1px, always hairline. Two stroke colors in circulation: solid `rgb(63,63,63)` for surfaces and `rgba(149,149,149,0.3)` for "secondary" chrome. A blue dashed border appears in slot/placeholder contexts only.

**Shadows.** Minimal. Elevation is communicated through color contrast, not blur. When shadows do appear, they're pure black at 40–65% alpha. No colored shadows.

**Protection gradients vs capsules.** Hero imagery uses **top-fade protection gradients**. Tags and small labels use **full pill capsules** (`border-radius: 999px`). These are deliberately distinct — don't mix them.

**Layout rules.** Marketing pages are 1920 wide with 160/320px side padding. Content columns max ~1280. Cards stretch-to-fit in a column, with interior 80–104px padding. Heavy use of absolute positioning in the Figma but semantically this is flex/grid with gap.

**Transparency & blur.** Used sparingly — `rgba(...)` for weak scheme backgrounds (`/15` alpha) and for soft borders. No backdrop-blur frosted glass.

**Imagery character.** Cool, saturated, digital. Violet and blue dominate. Sometimes orange as a pop. Never desaturated, never warm/golden, no grain, no b&w.

---

## ICONOGRAPHY

The Figma ships a **large outline + solid icon set** (~300+ icons, 24×24 base) styled in the exact idiom of Heroicons v2 — 1.5px stroke, rounded joins, evenly weighted. Categories observed in the file include Academic, Battery, Document (currency variants), Image, Ellipsis, Play/Pause, and many more.

**Approach.**
- Vector-only. 24×24 viewBox. Stroke 1.5 for outline, filled for solid variants.
- `currentColor` fill/stroke so icons inherit from text color.
- Named `outline/…` and `solid/…` in the Figma (the conventional Heroicons split).
- **No emoji in UI.** No unicode glyphs as icons.
- Custom brand icon: the 4-piece diamond mark (see `assets/once-ui-mark.svg`).

**In this design system we use Heroicons 2.x via CDN** (`https://unpkg.com/heroicons@2.x/...`) as the direct match for the Figma style. Substitution flagged: we did not ship a full icon font — use Heroicons outline by default and solid for selected / emphasised states.

Files shipped in `assets/`:
- `once-ui-mark.svg` — the 4-piece diamond brand mark (currentColor, 160×160).
- `once-ui-wordmark.svg` — "Once" wordmark (currentColor, 499×116).
- `brand-hero.png` — flagship brand hero image (dark with abstract geometry).
- `brand-intro.png` — secondary brand image.

---

## FONT SUBSTITUTION NOTES

All three brand fonts (Inter, Kodchasan, Nunito) are available on Google Fonts — we load them from `fonts.googleapis.com`. No substitution was needed. If you prefer to self-host, drop `.woff2` files into `fonts/` and swap the `@import` at the top of `colors_and_type.css`.

---

## Index

| File                    | What's in it |
|-------------------------|--------------|
| `README.md`             | This file |
| `SKILL.md`              | Agent-invocable skill entry point |
| `colors_and_type.css`   | All design tokens — colors, type, spacing, radii, shadows, motion |
| `assets/`               | Logos, hero images |
| `preview/`              | Small HTML cards shown in the Design System tab |
| `ui_kits/marketing/`    | Marketing-site UI kit — landing page recreation |
| `ui_kits/product/`      | Product-app UI kit — authenticated dashboard recreation |

---

## Sources

- **Figma:** "Once UI Official Design System (v3.4) (Community)" — mounted as virtual filesystem under `/` in the Figma browser tool. Key frames:
  - `/Resources/Brand-guidelines` (node `12208:244900`)
  - `/Resources/BrandBoard` (node `5413:99925`)
  - `/Landing/Marketing-pages`
  - `/Product/*`
  - `/Components/*`
  - `/Icons/Icons` (node `18233:181078`)
- **Codebase:** none provided.
