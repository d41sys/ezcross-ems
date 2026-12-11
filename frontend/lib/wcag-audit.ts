/**
 * Pure W3C WCAG 2.2 Level AA/AAA color contrast and stylesheet compliance utilities.
 * Zero external runtime dependencies.
 *
 * Reference standards:
 * - W3C WCAG 2.2 SC 1.4.3 Contrast (Minimum): >= 4.5:1 normal text, >= 3.0:1 large text
 * - W3C WCAG 2.2 SC 1.4.6 Contrast (Enhanced): >= 7.0:1 normal text, >= 4.5:1 large text
 * - W3C WCAG 2.2 SC 1.4.11 Non-text Contrast: >= 3.0:1 UI components and focus indicators
 * - W3C WCAG 2.2 SC 2.4.11 Focus Not Obscured (Minimum)
 * - W3C WCAG 2.2 SC 2.5.8 Target Size (Minimum): >= 24x24 CSS px
 */

export interface RgbaColor {
  readonly r: number
  readonly g: number
  readonly b: number
  readonly a: number
}

export type WcagContrastLevel =
  | 'aa-normal'
  | 'aa-large'
  | 'aa-ui'
  | 'aaa-normal'
  | 'aaa-large'

export interface ContrastEvaluation {
  readonly ratio: number
  readonly required: number
  readonly pass: boolean
  readonly level: WcagContrastLevel
}

export interface CssThemeVariables {
  readonly light: Record<string, string>
  readonly dark: Record<string, string>
}

export const WCAG_THRESHOLDS: Readonly<Record<WcagContrastLevel, number>> = {
  'aa-normal': 4.5,
  'aa-large': 3.0,
  'aa-ui': 3.0,
  'aaa-normal': 7.0,
  'aaa-large': 4.5,
}

const NAMED_COLORS: Readonly<Record<string, RgbaColor>> = {
  transparent: { r: 0, g: 0, b: 0, a: 0 },
  black: { r: 0, g: 0, b: 0, a: 1 },
  white: { r: 255, g: 255, b: 255, a: 1 },
}

const SRGB_LINEAR_THRESHOLD = 0.04045

function clamp(value: number, min: number, max: number): number {
  if (value < min) return min
  if (value > max) return max
  return value
}

function splitTopLevel(input: string, delimiter: string): string[] {
  const parts: string[] = []
  let depth = 0
  let start = 0
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i]
    if (ch === '(') depth += 1
    else if (ch === ')') depth = Math.max(0, depth - 1)
    else if (ch === delimiter && depth === 0) {
      parts.push(input.slice(start, i).trim())
      start = i + 1
    }
  }
  parts.push(input.slice(start).trim())
  return parts
}

function parseHexColor(trimmed: string): RgbaColor | null {
  const hex = trimmed.slice(1)
  if (!/^[0-9a-f]+$/i.test(hex)) return null

  if (hex.length === 3 || hex.length === 4) {
    const r = Number.parseInt(hex[0] + hex[0], 16)
    const g = Number.parseInt(hex[1] + hex[1], 16)
    const b = Number.parseInt(hex[2] + hex[2], 16)
    const a = hex.length === 4 ? Number.parseInt(hex[3] + hex[3], 16) / 255 : 1
    return { r, g, b, a }
  }

  if (hex.length === 6 || hex.length === 8) {
    const r = Number.parseInt(hex.slice(0, 2), 16)
    const g = Number.parseInt(hex.slice(2, 4), 16)
    const b = Number.parseInt(hex.slice(4, 6), 16)
    const a = hex.length === 8 ? Number.parseInt(hex.slice(6, 8), 16) / 255 : 1
    return { r, g, b, a }
  }

  return null
}

function parseRgbChannel(token: string): number | null {
  const trimmed = token.trim()
  if (trimmed.endsWith('%')) {
    const pct = Number.parseFloat(trimmed.slice(0, -1))
    if (!Number.isFinite(pct)) return null
    return clamp((pct / 100) * 255, 0, 255)
  }
  const value = Number.parseFloat(trimmed)
  if (!Number.isFinite(value)) return null
  return clamp(value, 0, 255)
}

function parseAlphaChannel(token: string): number | null {
  const trimmed = token.trim()
  if (trimmed.endsWith('%')) {
    const pct = Number.parseFloat(trimmed.slice(0, -1))
    if (!Number.isFinite(pct)) return null
    return clamp(pct / 100, 0, 1)
  }
  const value = Number.parseFloat(trimmed)
  if (!Number.isFinite(value)) return null
  return clamp(value, 0, 1)
}

function parseRgbFunction(body: string): RgbaColor | null {
  let channelsPart = body.trim()
  let alphaToken: string | null = null

  if (channelsPart.includes(',')) {
    const parts = splitTopLevel(channelsPart, ',')
    if (parts.length !== 3 && parts.length !== 4) return null
    const r = parseRgbChannel(parts[0])
    const g = parseRgbChannel(parts[1])
    const b = parseRgbChannel(parts[2])
    const a = parts.length === 4 ? parseAlphaChannel(parts[3]) : 1
    if (r === null || g === null || b === null || a === null) return null
    return { r, g, b, a }
  }

  const slashIndex = channelsPart.indexOf('/')
  if (slashIndex !== -1) {
    alphaToken = channelsPart.slice(slashIndex + 1).trim()
    channelsPart = channelsPart.slice(0, slashIndex).trim()
  }

  const tokens = channelsPart.split(/\s+/).filter(Boolean)
  if (tokens.length !== 3) return null

  const r = parseRgbChannel(tokens[0])
  const g = parseRgbChannel(tokens[1])
  const b = parseRgbChannel(tokens[2])
  const a = alphaToken !== null ? parseAlphaChannel(alphaToken) : 1
  if (r === null || g === null || b === null || a === null) return null
  return { r, g, b, a }
}

function parseColorMixComponent(component: string): { color: RgbaColor; weight: number | null } | null {
  const trimmed = component.trim()
  if (!trimmed) return null

  // Match optional percentage either trailing ("#fff 20%") or leading ("20% #fff") outside parens.
  const trailingPct = /^(.+?)\s+([+-]?(?:\d+\.?\d*|\.\d+))%$/.exec(trimmed)
  if (trailingPct) {
    const color = parseCssColor(trailingPct[1])
    const weight = Number.parseFloat(trailingPct[2])
    if (!color || !Number.isFinite(weight) || weight < 0 || weight > 100) return null
    return { color, weight }
  }

  const leadingPct = /^([+-]?(?:\d+\.?\d*|\.\d+))%\s+(.+)$/.exec(trimmed)
  if (leadingPct) {
    const weight = Number.parseFloat(leadingPct[1])
    const color = parseCssColor(leadingPct[2])
    if (!color || !Number.isFinite(weight) || weight < 0 || weight > 100) return null
    return { color, weight }
  }

  const color = parseCssColor(trimmed)
  if (!color) return null
  return { color, weight: null }
}

function parseColorMixFunction(body: string): RgbaColor | null {
  const args = splitTopLevel(body, ',')
  if (args.length !== 3) return null

  const colorSpace = args[0].toLowerCase().replace(/\s+/g, ' ')
  if (colorSpace !== 'in srgb') return null

  const first = parseColorMixComponent(args[1])
  const second = parseColorMixComponent(args[2])
  if (!first || !second) return null

  let p1: number
  let p2: number
  if (first.weight === null && second.weight === null) {
    p1 = 50
    p2 = 50
  } else if (first.weight !== null && second.weight === null) {
    p1 = first.weight
    p2 = 100 - p1
  } else if (first.weight === null && second.weight !== null) {
    p2 = second.weight
    p1 = 100 - p2
  } else {
    p1 = first.weight as number
    p2 = second.weight as number
  }

  const sum = p1 + p2
  if (sum <= 0) return null

  const alphaMultiplier = sum < 100 ? sum / 100 : 1
  const w1 = p1 / sum
  const w2 = p2 / sum

  // CSS Color 5 premultiplied sRGB interpolation.
  const rawAlpha = first.color.a * w1 + second.color.a * w2
  if (rawAlpha <= 0) {
    return { r: 0, g: 0, b: 0, a: 0 }
  }

  const r = (first.color.r * first.color.a * w1 + second.color.r * second.color.a * w2) / rawAlpha
  const g = (first.color.g * first.color.a * w1 + second.color.g * second.color.a * w2) / rawAlpha
  const b = (first.color.b * first.color.a * w1 + second.color.b * second.color.a * w2) / rawAlpha

  return {
    r: clamp(r, 0, 255),
    g: clamp(g, 0, 255),
    b: clamp(b, 0, 255),
    a: clamp(rawAlpha * alphaMultiplier, 0, 1),
  }
}

/**
 * Parse a CSS color string (`#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa`, `rgb(...)`,
 * `rgba(...)`, `color-mix(in srgb, ...)`, `transparent`, `black`, `white`) into RGBA.
 */
export function parseCssColor(input: string): RgbaColor | null {
  const trimmed = input.trim()
  if (!trimmed) return null

  const lower = trimmed.toLowerCase()
  if (lower in NAMED_COLORS) {
    return NAMED_COLORS[lower]
  }

  if (trimmed.startsWith('#')) {
    return parseHexColor(trimmed)
  }

  if (lower.endsWith(')')) {
    const openIdx = trimmed.indexOf('(')
    if (openIdx === -1) return null
    const fnName = lower.slice(0, openIdx).trim()
    const body = trimmed.slice(openIdx + 1, -1)

    if (fnName === 'rgb' || fnName === 'rgba') {
      return parseRgbFunction(body)
    }
    if (fnName === 'color-mix') {
      return parseColorMixFunction(body)
    }
  }

  return null
}

/**
 * Exact Porter-Duff source-over alpha compositing (`fg` over `bg`).
 */
export function compositeOver(fg: RgbaColor, bg: RgbaColor): RgbaColor {
  const alphaFg = clamp(fg.a, 0, 1)
  const alphaBg = clamp(bg.a, 0, 1)
  const outAlpha = alphaFg + alphaBg * (1 - alphaFg)

  if (outAlpha <= 0) {
    return { r: 0, g: 0, b: 0, a: 0 }
  }

  return {
    r: (fg.r * alphaFg + bg.r * alphaBg * (1 - alphaFg)) / outAlpha,
    g: (fg.g * alphaFg + bg.g * alphaBg * (1 - alphaFg)) / outAlpha,
    b: (fg.b * alphaFg + bg.b * alphaBg * (1 - alphaFg)) / outAlpha,
    a: outAlpha,
  }
}

function linearizeSrgbChannel(channel255: number): number {
  const s = clamp(channel255, 0, 255) / 255
  return s <= SRGB_LINEAR_THRESHOLD ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
}

/**
 * Exact W3C WCAG 2.2 relative luminance in [0, 1].
 */
export function relativeLuminance(color: RgbaColor): number {
  const r = linearizeSrgbChannel(color.r)
  const g = linearizeSrgbChannel(color.g)
  const b = linearizeSrgbChannel(color.b)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/**
 * Compute W3C WCAG 2.2 contrast ratio `(L1 + 0.05) / (L2 + 0.05)` in [1, 21].
 * Semi-transparent foreground colors are alpha-composited over `bg` first.
 */
export function contrastRatio(fg: RgbaColor, bg: RgbaColor): number {
  const effectiveFg = fg.a < 1 ? compositeOver(fg, bg) : fg
  const l1 = relativeLuminance(effectiveFg)
  const l2 = relativeLuminance(bg)
  const lighter = Math.max(l1, l2)
  const darker = Math.min(l1, l2)
  return (lighter + 0.05) / (darker + 0.05)
}

/**
 * Evaluate a foreground/background pair against a W3C WCAG 2.2 contrast level.
 */
export function evaluateContrastPair(
  fg: RgbaColor | string,
  bg: RgbaColor | string,
  level: WcagContrastLevel = 'aa-normal',
): ContrastEvaluation {
  const fgColor = typeof fg === 'string' ? parseCssColor(fg) : fg
  const bgColor = typeof bg === 'string' ? parseCssColor(bg) : bg

  if (!fgColor) {
    throw new Error(`Invalid foreground CSS color: ${String(fg)}`)
  }
  if (!bgColor) {
    throw new Error(`Invalid background CSS color: ${String(bg)}`)
  }

  const ratio = contrastRatio(fgColor, bgColor)
  const required = WCAG_THRESHOLDS[level]

  return {
    ratio,
    required,
    pass: ratio >= required,
    level,
  }
}

function stripCssComments(cssSource: string): string {
  return cssSource.replace(/\/\*[\s\S]*?\*\//g, '')
}

function classifyThemeSelector(rawSelector: string): { light: boolean; dark: boolean } {
  const selector = rawSelector.trim().replace(/\s+/g, ' ')
  if (!selector) return { light: false, dark: false }

  // Ignore descendant rules (e.g. `:root:has(...) ::selection` or `:root:has(...) :where(...)`).
  if (selector.includes(' ') || selector.includes('::')) {
    return { light: false, dark: false }
  }

  // Exact `:root` sets base tokens for light and inherited base tokens for dark.
  if (selector === ':root') {
    return { light: true, dark: true }
  }

  if (selector === '.dark' || selector === ':root.dark') {
    return { light: false, dark: true }
  }

  // Workbench look root overrides (`workbench-look.css`).
  if (selector === ":root:has([data-look='workbench'])" || selector === ':root:has([data-look="workbench"])') {
    return { light: true, dark: true }
  }
  if (
    selector === ":root:not(.dark):has([data-look='workbench'])" ||
    selector === ':root:not(.dark):has([data-look="workbench"])'
  ) {
    return { light: true, dark: false }
  }
  if (
    selector === ":root.dark:has([data-look='workbench'])" ||
    selector === ':root.dark:has([data-look="workbench"])'
  ) {
    return { light: false, dark: true }
  }

  return { light: false, dark: false }
}

function extractCustomPropertiesFromBlock(blockBody: string): Array<[string, string]> {
  const declarations: Array<[string, string]> = []
  let depth = 0
  let start = 0

  for (let i = 0; i <= blockBody.length; i += 1) {
    const ch = i < blockBody.length ? blockBody[i] : ';'
    if (ch === '(') depth += 1
    else if (ch === ')') depth = Math.max(0, depth - 1)
    else if (ch === ';' && depth === 0) {
      const stmt = blockBody.slice(start, i).trim()
      start = i + 1
      if (!stmt.startsWith('--')) continue
      const colonIdx = stmt.indexOf(':')
      if (colonIdx === -1) continue
      const name = stmt.slice(0, colonIdx).trim()
      const value = stmt.slice(colonIdx + 1).trim()
      if (name && value) {
        declarations.push([name, value])
      }
    }
  }

  return declarations
}

function lastStatementSegment(rawHeader: string): string {
  let depth = 0
  let lastSemi = -1
  for (let i = 0; i < rawHeader.length; i += 1) {
    const ch = rawHeader[i]
    if (ch === '(') depth += 1
    else if (ch === ')') depth = Math.max(0, depth - 1)
    else if (ch === ';' && depth === 0) lastSemi = i
  }
  return (lastSemi === -1 ? rawHeader : rawHeader.slice(lastSemi + 1)).trim()
}

function walkCssBlocks(
  css: string,
  light: Record<string, string>,
  dark: Record<string, string>,
): void {
  let cursor = 0
  const length = css.length

  while (cursor < length) {
    const openBrace = css.indexOf('{', cursor)
    if (openBrace === -1) break

    const header = lastStatementSegment(css.slice(cursor, openBrace))
    let depth = 1
    let pos = openBrace + 1
    while (pos < length && depth > 0) {
      if (css[pos] === '{') depth += 1
      else if (css[pos] === '}') depth -= 1
      pos += 1
    }

    const body = css.slice(openBrace + 1, pos - 1)
    cursor = pos

    if (!header) continue

    // Descend into `@layer base { ... }` (and generic `@layer` wrappers), skip `@theme` / `@media` / `@keyframes`.
    if (header.startsWith('@')) {
      if (/^@layer\b/i.test(header)) {
        walkCssBlocks(body, light, dark)
      }
      continue
    }

    const selectors = splitTopLevel(header, ',')
    let appliesLight = false
    let appliesDark = false
    for (const sel of selectors) {
      const target = classifyThemeSelector(sel)
      if (target.light) appliesLight = true
      if (target.dark) appliesDark = true
    }

    if (!appliesLight && !appliesDark) continue

    const props = extractCustomPropertiesFromBlock(body)
    for (const [name, value] of props) {
      if (appliesLight) light[name] = value
      if (appliesDark) dark[name] = value
    }
  }
}

/**
 * Extract `:root` (light) and `.dark` (dark) CSS custom properties from one or more
 * stylesheets in cascade order (including `@layer base` and workbench-look overrides).
 */
export function extractCssVariables(cssSource: string): CssThemeVariables {
  const cleaned = stripCssComments(cssSource)
  const light: Record<string, string> = {}
  const dark: Record<string, string> = {}
  walkCssBlocks(cleaned, light, dark)
  return { light, dark }
}

/**
 * Recursively resolve CSS `var(--token)` references inside a CSS value string.
 */
export function resolveCssValue(
  rawValue: string,
  variables: Readonly<Record<string, string>>,
  maxDepth = 20,
): string {
  let current = rawValue.trim()

  for (let step = 0; step < maxDepth; step += 1) {
    const varIdx = current.indexOf('var(')
    if (varIdx === -1) return current

    let depth = 0
    let endIdx = -1
    for (let i = varIdx + 3; i < current.length; i += 1) {
      if (current[i] === '(') depth += 1
      else if (current[i] === ')') {
        depth -= 1
        if (depth === 0) {
          endIdx = i
          break
        }
      }
    }
    if (endIdx === -1) return current

    const inner = current.slice(varIdx + 4, endIdx).trim()
    const parts = splitTopLevel(inner, ',')
    const tokenName = parts[0].trim()
    const fallback = parts.length > 1 ? parts.slice(1).join(',').trim() : null

    const replacement = variables[tokenName] ?? fallback
    if (replacement === undefined || replacement === null) {
      return current
    }

    current = `${current.slice(0, varIdx)}${replacement}${current.slice(endIdx + 1)}`
  }

  return current
}

/**
 * Resolve a CSS custom property name (e.g. `--text-muted`) or CSS color expression
 * against a theme variable table, optionally compositing semi-transparent results over `backdrop`.
 */
export function resolveThemeColor(
  tokenOrValue: string,
  variables: Readonly<Record<string, string>>,
  backdrop?: RgbaColor,
): RgbaColor | null {
  const raw = tokenOrValue.trim().startsWith('--')
    ? variables[tokenOrValue.trim()]
    : tokenOrValue
  if (!raw) return null

  const resolved = resolveCssValue(raw, variables)
  const parsed = parseCssColor(resolved)
  if (!parsed) return null

  if (backdrop && parsed.a < 1) {
    return compositeOver(parsed, backdrop)
  }
  return parsed
}

/**
 * Extract all numeric `scroll-margin-top` values in CSS pixels (converting `rem` at 16px).
 * Used to enforce W3C WCAG 2.2 SC 2.4.11 (Focus Not Obscured — Minimum).
 */
export function parseScrollMarginTopPx(cssSource: string): number[] {
  const cleaned = stripCssComments(cssSource)
  const matches = cleaned.matchAll(/scroll-margin-top\s*:\s*([0-9]+(?:\.[0-9]+)?)(px|rem)/gi)
  const values: number[] = []
  for (const match of matches) {
    const num = Number.parseFloat(match[1])
    const unit = match[2].toLowerCase()
    if (!Number.isFinite(num)) continue
    values.push(unit === 'rem' ? num * 16 : num)
  }
  return values
}

/**
 * Check whether a stylesheet contains a non-empty `@media (prefers-reduced-motion: reduce)` block.
 */
export function hasReducedMotionRule(cssSource: string): boolean {
  const cleaned = stripCssComments(cssSource)
  const pattern = /@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{([^}]+(?:\{[^}]*\}[^}]*)*)\}/i
  const match = pattern.exec(cleaned)
  return Boolean(match && match[1].trim().length > 0)
}

/**
 * W3C WCAG 2.2 SC 2.5.8 Target Size (Minimum): interactive targets must be at least 24x24 CSS px.
 */
export function meetsMinimumTargetSize(
  widthPx: number,
  heightPx: number,
  minimumPx = 24,
): boolean {
  return (
    Number.isFinite(widthPx) &&
    Number.isFinite(heightPx) &&
    widthPx >= minimumPx &&
    heightPx >= minimumPx
  )
}
