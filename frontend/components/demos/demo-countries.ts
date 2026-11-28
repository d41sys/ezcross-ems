import type { BadgeVariant } from '@/components/ui'

export interface DemoCountry {
  code: 'NL' | 'SE' | 'BE'
  label: string
  badge: BadgeVariant
  /** Token colour for SVG fills (map pins, tooltip figures). */
  color: string
  /** Background class for decorative marks (legend dot, card accent rule). */
  fillClass: string
}

/** One palette shared by the map, legend, filter and site cards. */
export const DEMO_COUNTRIES: DemoCountry[] = [
  { code: 'NL', label: 'Netherlands', badge: 'info', color: 'var(--status-blue)', fillClass: 'bg-(--status-blue)' },
  { code: 'SE', label: 'Sweden', badge: 'warning', color: 'var(--warning-solid)', fillClass: 'bg-(--warning-solid)' },
  { code: 'BE', label: 'Belgium', badge: 'market_price', color: 'var(--status-violet)', fillClass: 'bg-(--status-violet)' },
]

export function demoCountry(code: string): DemoCountry | undefined {
  return DEMO_COUNTRIES.find((country) => country.code === code)
}
