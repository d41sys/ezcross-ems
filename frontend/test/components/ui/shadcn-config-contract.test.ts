import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import { resolve } from 'path'

const root = resolve(__dirname, '../../../..')
const configPath = resolve(root, 'frontend/components.json')
const globalsPath = resolve(root, 'frontend/app/globals.css')

function readJSON(path: string) {
  return JSON.parse(readFileSync(path, 'utf-8'))
}

function readCSS(path: string) {
  return readFileSync(path, 'utf-8')
}

describe('Shadcn configuration contract', () => {
  const config = readJSON(configPath)
  const css = readCSS(globalsPath)

  it('has empty tailwind config path (CSS-only theming)', () => {
    expect(config.tailwind.config).toBe('')
  })

  it('uses lucide icon library', () => {
    expect(config.iconLibrary).toBe('lucide')
  })

  it('enables RSC support', () => {
    expect(config.rsc).toBe(true)
  })

  it('enables CSS variables', () => {
    expect(config.tailwind.cssVariables).toBe(true)
  })

  it('uses the default style', () => {
    expect(config.style).toBe('default')
  })

  it('preserves DigiRES alias configuration', () => {
    expect(config.aliases.components).toBe('@/components')
    expect(config.aliases.utils).toBe('@/lib/utils')
    expect(config.aliases.ui).toBe('@/components/ui')
    expect(config.aliases.lib).toBe('@/lib')
    expect(config.aliases.hooks).toBe('@/hooks')
  })

  it('globals.css defines Shadcn semantic background variable', () => {
    expect(css).toMatch(/--background\s*:/)
  })

  it('globals.css defines Shadcn semantic foreground variable', () => {
    expect(css).toMatch(/--foreground\s*:/)
  })

  it('globals.css defines Shadcn primary color', () => {
    expect(css).toMatch(/--primary\s*:/)
  })

  it('globals.css defines Shadcn destructive color', () => {
    expect(css).toMatch(/--destructive\s*:/)
  })

  it('globals.css preserves DigiRES node color tokens', () => {
    expect(css).toMatch(/--node-(pv|bess|grid|heat-pump|boiler)/)
  })

  it('globals.css preserves DigiRES energy color tokens', () => {
    expect(css).toMatch(/--color-energy-(solar|battery|ev|heatpump)/)
  })
})
