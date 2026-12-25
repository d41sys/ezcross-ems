import type { BuildingProfileKind, BuildingProfileSummary } from '@/lib/api'

const KINDS: { kind: BuildingProfileKind; label: string }[] = [
  { kind: 'demand', label: 'demand' },
  { kind: 'pv', label: 'PV' },
]

/** Years with every profile a comparison needs, newest first. */
function readyYears(profiles: readonly BuildingProfileSummary[]): number[] {
  const years = [...new Set(profiles.map((profile) => profile.year))].sort((a, b) => b - a)
  return years.filter((year) => KINDS.every(({ kind }) => profiles.some((p) => p.kind === kind && p.year === year)))
}

/** The year to show in the form: the current one while it can run, else the newest that can, else the newest there is. */
export function startYear(profiles: readonly BuildingProfileSummary[], current: number): number {
  const ready = readyYears(profiles)
  if (ready.length > 0) return ready.includes(current) ? current : ready[0]
  return profiles.length > 0 ? Math.max(...profiles.map((profile) => profile.year)) : current
}

/** What is still needed to run a comparison for `year`; empty when nothing is. */
export function missingProfiles(profiles: readonly BuildingProfileSummary[], year: number): string {
  const missing = KINDS.filter(({ kind }) => !profiles.some((p) => p.kind === kind && p.year === year))
  if (missing.length === 0) return ''
  if (profiles.length === 0) return 'Upload both demand and PV profiles first'
  const need = `No ${missing.map(({ label }) => label).join(' or ')} profile for ${year}`
  const ready = readyYears(profiles)
  return ready.length > 0 ? `${need}. Ready to run: ${ready.join(', ')}.` : `${need} yet`
}
