import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

describe('CSP font policy', () => {
  const config = readFileSync(join(process.cwd(), 'next.config.mjs'), 'utf8')

  it('allows Google font stylesheets and font files when external fonts are requested', () => {
    expect(config).toContain("style-src 'self' 'unsafe-inline' https://fonts.googleapis.com")
    expect(config).toContain("font-src 'self' https://fonts.gstatic.com")
  })
})
