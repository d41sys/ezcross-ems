import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

// WCAG 2.4.2 Page Titled: every route needs a title that names it. Without route metadata a page
// inherits the root layout's generic site title, so every such tab reads the same.
// Page metadata applies to that page only; layout metadata applies to the whole subtree.
const APP = path.join(process.cwd(), 'app')
const ROUTE_GROUPS = ['(dashboard)', '(auth)']
const DECLARES_METADATA = /export (const metadata\b|(async )?function generateMetadata\b)/

function pagesUnder(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) return pagesUnder(full)
    return entry.name === 'page.tsx' ? [full] : []
  })
}

function declaresMetadata(file: string): boolean {
  return fs.existsSync(file) && DECLARES_METADATA.test(fs.readFileSync(file, 'utf8'))
}

function hasRouteTitle(page: string): boolean {
  if (declaresMetadata(page)) return true
  // Walk up the layouts, stopping below the root layout (it holds the generic site title).
  for (let dir = path.dirname(page); dir !== APP; dir = path.dirname(dir)) {
    if (declaresMetadata(path.join(dir, 'layout.tsx'))) return true
  }
  return false
}

// Legacy routes that only forward elsewhere never render, so they need no title.
function isRedirectOnly(page: string): boolean {
  const source = fs.readFileSync(page, 'utf8')
  return /\bredirect\(/.test(source) && !/\bauth\(\)/.test(source) && !/return\s*\(?\s*</.test(source)
}

describe('route titles', () => {
  it('gives every rendered dashboard and auth page a route-specific title', () => {
    const pages = ROUTE_GROUPS.flatMap((group) => pagesUnder(path.join(APP, group)))
    expect(pages.length).toBeGreaterThan(20)

    const untitled = pages
      .filter((page) => !isRedirectOnly(page) && !hasRouteTitle(page))
      .map((page) => path.relative(APP, page))

    expect(untitled).toEqual([])
  })
})
