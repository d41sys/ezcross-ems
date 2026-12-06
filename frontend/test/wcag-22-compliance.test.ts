import fs from 'node:fs'
import path from 'node:path'
import React from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { DashboardShell } from '@/components/layout/dashboard-shell'
import { buttonVariants } from '@/components/ui/button'
import {
  compositeOver,
  contrastRatio,
  evaluateContrastPair,
  extractCssVariables,
  hasReducedMotionRule,
  meetsMinimumTargetSize,
  parseCssColor,
  parseScrollMarginTopPx,
  relativeLuminance,
  resolveThemeColor,
  type WcagContrastLevel,
} from '@/lib/wcag-audit'

let mockPathname = '/dashboard'

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}))

vi.mock('@/components/layout/topbar', () => ({
  TopBar: () =>
    React.createElement(
      'header',
      { role: 'banner', 'data-testid': 'mock-topbar', className: 'flex h-10 items-center' },
      React.createElement('button', { type: 'button', className: 'h-7 px-2' }, 'Search'),
    ),
}))

const APP_DIR = path.resolve(__dirname, '../app')
const GLOBALS_CSS_PATH = path.join(APP_DIR, 'globals.css')
const WORKBENCH_CSS_PATH = path.join(APP_DIR, 'workbench-look.css')
const TOPBAR_TSX_PATH = path.resolve(__dirname, '../components/layout/topbar.tsx')

const globalsCss = fs.readFileSync(GLOBALS_CSS_PATH, 'utf8')
const workbenchCss = fs.readFileSync(WORKBENCH_CSS_PATH, 'utf8')
const combinedCss = `${globalsCss}\n${workbenchCss}`

interface TokenPairSpec {
  readonly label: string
  readonly fg: string
  readonly bg: string
  readonly bgBackdrop?: string
  readonly level: WcagContrastLevel
}

function assertThemePairs(
  themeName: 'light' | 'dark',
  variables: Readonly<Record<string, string>>,
  pairs: readonly TokenPairSpec[],
): void {
  for (const pair of pairs) {
    const backdropColor = pair.bgBackdrop
      ? resolveThemeColor(pair.bgBackdrop, variables)
      : undefined
    if (pair.bgBackdrop && !backdropColor) {
      throw new Error(`[${themeName}] Failed to resolve backdrop token ${pair.bgBackdrop} for "${pair.label}"`)
    }

    const bgColor = resolveThemeColor(pair.bg, variables, backdropColor ?? undefined)
    if (!bgColor) {
      throw new Error(`[${themeName}] Failed to resolve background token ${pair.bg} for "${pair.label}"`)
    }

    const fgColor = resolveThemeColor(pair.fg, variables)
    if (!fgColor) {
      throw new Error(`[${themeName}] Failed to resolve foreground token ${pair.fg} for "${pair.label}"`)
    }

    const result = evaluateContrastPair(fgColor, bgColor, pair.level)
    expect(
      result.pass,
      `[${themeName}] ${pair.label} (${pair.fg} on ${pair.bg}) failed WCAG 2.2 ${pair.level}: ${result.ratio.toFixed(2)}:1 < ${result.required}:1`,
    ).toBe(true)
  }
}

function parseTailwindSpacingPx(classNames: string, prefix: 'h' | 'w' | 'size'): number | null {
  const tokenRegex = new RegExp(`^${prefix}-(\\d+(?:\\.\\d+)?)$`)
  for (const token of classNames.split(/\s+/)) {
    const match = tokenRegex.exec(token)
    if (match) {
      return Number.parseFloat(match[1]) * 4
    }
  }
  return null
}

describe('wcag-audit pure math utility (W3C WCAG 2.2)', () => {
  it('computes exact W3C reference contrast ratios', () => {
    const black = parseCssColor('#000000')!
    const white = parseCssColor('#ffffff')!
    const brandGreen = parseCssColor('#0B6E3B')!
    const mutedInk = parseCssColor('#6e6e73')!

    expect(relativeLuminance(black)).toBe(0)
    expect(relativeLuminance(white)).toBe(1)
    expect(contrastRatio(black, white)).toBeCloseTo(21, 5)
    expect(contrastRatio(white, white)).toBeCloseTo(1, 5)

    // DESIGN.md Workbench Green (#0B6E3B) with white text is ~6.35:1
    const brandRatio = contrastRatio(white, brandGreen)
    expect(brandRatio).toBeGreaterThan(6.3)
    expect(brandRatio).toBeLessThan(6.4)

    // DESIGN.md Muted Ink (#6e6e73) on white is ~5.07:1 (>= 4.5:1 AA)
    const mutedEval = evaluateContrastPair(mutedInk, white, 'aa-normal')
    expect(mutedEval.pass).toBe(true)
    expect(mutedEval.ratio).toBeGreaterThanOrEqual(4.5)
    expect(mutedEval.ratio).toBeCloseTo(5.07, 1)
  })

  it('parses hex, rgb, rgba, space/slash syntax, named colors, and color-mix(in srgb, ...)', () => {
    expect(parseCssColor('#0f8')).toEqual({ r: 0, g: 255, b: 136, a: 1 })
    expect(parseCssColor('#141416')).toEqual({ r: 20, g: 20, b: 22, a: 1 })
    expect(parseCssColor('#ffffff80')?.a).toBeCloseTo(128 / 255, 4)
    expect(parseCssColor('rgb(13, 122, 66)')).toEqual({ r: 13, g: 122, b: 66, a: 1 })
    expect(parseCssColor('rgba(48, 191, 116, 0.65)')).toEqual({ r: 48, g: 191, b: 116, a: 0.65 })
    expect(parseCssColor('rgb(255 255 255 / 50%)')).toEqual({ r: 255, g: 255, b: 255, a: 0.5 })
    expect(parseCssColor('transparent')).toEqual({ r: 0, g: 0, b: 0, a: 0 })
    expect(parseCssColor('not-a-color')).toBeNull()

    const mixedOpaque = parseCssColor('color-mix(in srgb, #000000 50%, #ffffff)')
    expect(mixedOpaque).not.toBeNull()
    expect(mixedOpaque!.r).toBeCloseTo(127.5, 4)
    expect(mixedOpaque!.a).toBeCloseTo(1, 4)

    const mixedTranslucent = parseCssColor('color-mix(in srgb, #f59e0b 14%, transparent)')
    expect(mixedTranslucent).not.toBeNull()
    expect(mixedTranslucent!.r).toBeCloseTo(245, 4)
    expect(mixedTranslucent!.g).toBeCloseTo(158, 4)
    expect(mixedTranslucent!.b).toBeCloseTo(11, 4)
    expect(mixedTranslucent!.a).toBeCloseTo(0.14, 4)
  })

  it('performs exact Porter-Duff source-over alpha compositing', () => {
    const halfBlack = { r: 0, g: 0, b: 0, a: 0.5 }
    const white = { r: 255, g: 255, b: 255, a: 1 }
    const composited = compositeOver(halfBlack, white)

    expect(composited.r).toBeCloseTo(127.5, 4)
    expect(composited.g).toBeCloseTo(127.5, 4)
    expect(composited.b).toBeCloseTo(127.5, 4)
    expect(composited.a).toBeCloseTo(1, 4)

    // Semi-transparent foreground in contrastRatio matches explicit compositing
    expect(contrastRatio(halfBlack, white)).toBeCloseTo(contrastRatio(composited, white), 6)
  })

  it('enforces WCAG 2.2 AA/AAA thresholds and SC 2.5.8 target sizes', () => {
    expect(evaluateContrastPair('#767676', '#ffffff', 'aa-normal').pass).toBe(true)
    expect(evaluateContrastPair('#777777', '#ffffff', 'aa-normal').pass).toBe(false)
    expect(evaluateContrastPair('#777777', '#ffffff', 'aa-ui').pass).toBe(true)
    expect(evaluateContrastPair('#595959', '#ffffff', 'aaa-normal').pass).toBe(true)

    expect(meetsMinimumTargetSize(28, 28)).toBe(true)
    expect(meetsMinimumTargetSize(24, 24)).toBe(true)
    expect(meetsMinimumTargetSize(23, 28)).toBe(false)
    expect(meetsMinimumTargetSize(28, 20)).toBe(false)
  })
})

describe('Live shipped CSS token WCAG 2.2 AA contrast gate', () => {
  const themeVars = extractCssVariables(combinedCss)

  const LIGHT_PAIRS: readonly TokenPairSpec[] = [
    { label: 'Primary CTA text on primary bg', fg: '--interactive-primary-text', bg: '--interactive-primary-bg', level: 'aa-normal' },
    { label: 'Primary CTA text on primary hover', fg: '--interactive-primary-text', bg: '--interactive-primary-hover', level: 'aa-normal' },
    { label: 'Destructive CTA text on danger solid', fg: '--destructive-foreground', bg: '--destructive', level: 'aa-normal' },
    { label: 'Primary ink on white panel surface', fg: '--text-default', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Primary ink on canvas ground', fg: '--text-default', bg: '--page-bg', level: 'aa-normal' },
    { label: 'Soft ink on white panel surface', fg: '--text-soft', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Soft ink on canvas ground', fg: '--text-soft', bg: '--page-bg', level: 'aa-normal' },
    { label: 'Muted ink on white panel surface', fg: '--text-muted', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Muted ink on canvas ground', fg: '--text-muted', bg: '--page-bg', level: 'aa-normal' },
    { label: 'Muted ink on subtle surface', fg: '--text-muted', bg: '--surface-subtle', level: 'aa-normal' },
    { label: 'Secondary button text on secondary bg', fg: '--interactive-secondary-text', bg: '--interactive-secondary-bg', level: 'aa-normal' },
    { label: 'Selected accent text on selected wash', fg: '--accent-text', bg: '--interactive-selected-bg', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Accent text on white panel surface', fg: '--accent-text', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Focus ring on white panel surface (SC 1.4.11)', fg: '--ring', bg: '--surface-bg', level: 'aa-ui' },
    { label: 'Focus ring on canvas ground (SC 1.4.11)', fg: '--ring', bg: '--page-bg', level: 'aa-ui' },
    { label: 'Success badge text on success fill', fg: '--success-foreground', bg: '--success-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Warning badge text on warning fill', fg: '--warning-foreground', bg: '--warning-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Info badge text on info fill', fg: '--info-foreground', bg: '--info-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Danger badge text on danger fill', fg: '--danger-foreground', bg: '--danger-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
  ]

  const DARK_PAIRS: readonly TokenPairSpec[] = [
    { label: 'Primary CTA text on primary bg', fg: '--interactive-primary-text', bg: '--interactive-primary-bg', level: 'aa-normal' },
    { label: 'Primary CTA text on primary hover', fg: '--interactive-primary-text', bg: '--interactive-primary-hover', level: 'aa-normal' },
    { label: 'Destructive CTA text on danger solid', fg: '--destructive-foreground', bg: '--destructive', level: 'aa-normal' },
    { label: 'Primary ink on dark panel surface', fg: '--text-default', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Primary ink on dark canvas ground', fg: '--text-default', bg: '--page-bg', level: 'aa-normal' },
    { label: 'Primary ink on dark elevated card', fg: '--text-default', bg: '--surface-default', level: 'aa-normal' },
    { label: 'Soft ink on dark panel surface', fg: '--text-soft', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Soft ink on dark elevated card', fg: '--text-soft', bg: '--surface-default', level: 'aa-normal' },
    { label: 'Muted ink on dark panel surface', fg: '--text-muted', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Muted ink on dark elevated card', fg: '--text-muted', bg: '--surface-default', level: 'aa-normal' },
    { label: 'Muted ink on dark subtle surface', fg: '--text-muted', bg: '--surface-subtle', level: 'aa-normal' },
    { label: 'Secondary button text on dark secondary bg', fg: '--interactive-secondary-text', bg: '--interactive-secondary-bg', level: 'aa-normal' },
    { label: 'Selected accent text on dark selected wash', fg: '--accent-text', bg: '--interactive-selected-bg', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Accent text on dark panel surface', fg: '--accent-text', bg: '--surface-bg', level: 'aa-normal' },
    { label: 'Focus ring on dark panel surface (SC 1.4.11)', fg: '--ring', bg: '--surface-bg', level: 'aa-ui' },
    { label: 'Focus ring on dark canvas ground (SC 1.4.11)', fg: '--ring', bg: '--page-bg', level: 'aa-ui' },
    { label: 'Focus ring on dark subtle surface (SC 1.4.11)', fg: '--ring', bg: '--surface-subtle', level: 'aa-ui' },
    { label: 'Success badge text on dark success fill', fg: '--success-foreground', bg: '--success-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Warning badge text on dark warning fill', fg: '--warning-foreground', bg: '--warning-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Info badge text on dark info fill', fg: '--info-foreground', bg: '--info-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
    { label: 'Danger badge text on dark danger fill', fg: '--danger-foreground', bg: '--danger-surface', bgBackdrop: '--surface-bg', level: 'aa-normal' },
  ]

  it('passes every critical light-theme foreground/background pair against WCAG 2.2 AA', () => {
    assertThemePairs('light', themeVars.light, LIGHT_PAIRS)
  })

  it('passes every critical dark-theme foreground/background pair against WCAG 2.2 AA', () => {
    assertThemePairs('dark', themeVars.dark, DARK_PAIRS)
  })

  it('fails the gate when a CSS token regresses below WCAG 2.2 AA contrast (negative meta-test)', () => {
    const regressedCss = `${combinedCss}\n:root:not(.dark):has([data-look='workbench']) { --neutral-on-background-weak: #a1a1aa; }`
    const regressedVars = extractCssVariables(regressedCss)
    const fg = resolveThemeColor('--text-muted', regressedVars.light)!
    const bg = resolveThemeColor('--page-bg', regressedVars.light)!

    const evaluation = evaluateContrastPair(fg, bg, 'aa-normal')
    expect(evaluation.pass).toBe(false)
    expect(evaluation.ratio).toBeLessThan(4.5)
  })
})

describe('Live shipped CSS motion and focus-not-obscured gates (SC 2.3.3, 2.4.7, 2.4.11)', () => {
  it('ships @media (prefers-reduced-motion: reduce) rules including scroll-behavior reset', () => {
    expect(hasReducedMotionRule(globalsCss)).toBe(true)
    expect(globalsCss).toMatch(/@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)[\s\S]*scroll-behavior\s*:\s*auto/i)
  })

  it('ships focus-visible indicator and scroll-margin-top >= 48px clearing the sticky topbar (SC 2.4.7 & 2.4.11)', () => {
    expect(globalsCss).toMatch(/:focus-visible\s*\{[\s\S]*?box-shadow\s*:\s*0 0 0 2px var\(--ring\)/)

    const marginsPx = parseScrollMarginTopPx(combinedCss)
    expect(marginsPx.length).toBeGreaterThan(0)
    expect(Math.max(...marginsPx)).toBeGreaterThanOrEqual(48)
  })
})

describe('DashboardShell landmarks, skip-link focus transfer, and target size (SC 2.4.1 & 2.5.8)', () => {
  it('exposes banner and focusable main landmarks and moves focus to #main-content on skip link activation', () => {
    mockPathname = '/dashboard'
    const Shell = DashboardShell as React.FC<{
      userName: string
      userEmail: string
      children?: React.ReactNode
    }>
    render(
      React.createElement(
        Shell,
        { userName: 'Maya Chen', userEmail: 'maya@example.com' },
        React.createElement('h1', null, 'Workbench overview'),
      ),
    )

    const skipLink = screen.getByRole('link', { name: 'Skip to main content' })
    const main = screen.getByRole('main', { name: 'Dashboard content' })
    const banner = screen.getByRole('banner')

    expect(skipLink).toHaveAttribute('href', '#main-content')
    expect(main).toHaveAttribute('id', 'main-content')
    expect(main).toHaveAttribute('tabindex', '-1')
    expect(banner).toBeInTheDocument()

    fireEvent.click(skipLink)
    expect(document.activeElement).toBe(main)
  })

  it('keeps workbench button primitives and topbar controls >= 24x24 CSS px (SC 2.5.8)', () => {
    const standardSizes: Array<{ name: 'default' | 'sm' | 'lg' | 'icon' | 'icon-sm'; minW: number; minH: number }> = [
      { name: 'default', minW: 28, minH: 28 },
      { name: 'sm', minW: 28, minH: 28 },
      { name: 'lg', minW: 44, minH: 44 },
      { name: 'icon', minW: 28, minH: 28 },
      { name: 'icon-sm', minW: 28, minH: 28 },
    ]

    for (const spec of standardSizes) {
      const classes = buttonVariants({ size: spec.name })
      const heightPx = parseTailwindSpacingPx(classes, 'h') ?? parseTailwindSpacingPx(classes, 'size')
      expect(heightPx, `Button size="${spec.name}" must declare an explicit >=24px height`).not.toBeNull()
      expect(heightPx!).toBeGreaterThanOrEqual(spec.minH)
      expect(meetsMinimumTargetSize(spec.minW, heightPx!)).toBe(true)
    }

    // Verify topbar interactive buttons use h-7 (28px >= 24px) inside an h-10 (40px) header
    const topbarSource = fs.readFileSync(TOPBAR_TSX_PATH, 'utf8')
    const headerHeightMatch = /<header[\s\S]*?className="[^"]*\bh-(\d+)\b/.exec(topbarSource)
    expect(headerHeightMatch).not.toBeNull()
    const headerHeightPx = Number.parseInt(headerHeightMatch![1], 10) * 4
    expect(headerHeightPx).toBeLessThanOrEqual(48)

    // Scroll margin must clear the actual shipped topbar height
    const scrollMargins = parseScrollMarginTopPx(combinedCss)
    expect(Math.max(...scrollMargins)).toBeGreaterThan(headerHeightPx)

    // Every sized topbar button is >= 24px tall
    const buttonHeights = [...topbarSource.matchAll(/<Button[\s\S]*?className=[\s\S]*?\b(?:h|size)-(\d+)\b/g)]
    expect(buttonHeights.length).toBeGreaterThan(0)
    for (const match of buttonHeights) {
      const px = Number.parseInt(match[1], 10) * 4
      expect(meetsMinimumTargetSize(px, px)).toBe(true)
    }
  })
})
