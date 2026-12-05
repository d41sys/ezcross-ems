'use client'

import {
  HeatPumpWorkbenchIcon,
  PeakBatteryIcon,
  SunWorkbenchIcon,
  type WorkbenchIcon,
} from '@/components/ui'
import type { Asset, Building } from '@/lib/api'
import { cn, formatEnergy, formatPower } from '@/lib/utils'
import { CHIP_COLORS } from './nodes/building-node'

const META = 'text-xs text-(--text-muted)'

// The shared formatters always print one decimal; a whole number reads better in a narrow panel.
const power = (kw: number) => formatPower(kw).replace('.0 ', ' ')
const energy = (kwh: number) => formatEnergy(kwh).replace('.0 ', ' ')

function sum(values: number[]): number {
  return values.reduce((total, value) => total + value, 0)
}

function Swatch({ className }: { className: string }) {
  return <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-[2px]', className)} />
}

interface Row {
  label: string
  value: string
  swatch?: string
  icon?: WorkbenchIcon
  /** Background and ink of the square the icon sits in. */
  tint?: { background: string; color: string }
}

function Rows({ rows }: { rows: Row[] }) {
  return (
    <dl className="flex flex-col gap-1.5">
      {rows.map((row) => (
        <div key={row.label} className="flex items-center justify-between gap-3">
          <dt className="flex min-w-0 items-center gap-2 text-(--text-muted)">
            {row.icon && (
              <span aria-hidden="true" className="flex size-5 shrink-0 items-center justify-center rounded-[4px]" style={row.tint}>
                <row.icon className="size-3.5" />
              </span>
            )}
            {row.swatch && <Swatch className={row.swatch} />}
            <span className="truncate">{row.label}</span>
          </dt>
          <dd className="shrink-0 font-medium tabular-nums">{row.value}</dd>
        </div>
      ))}
    </dl>
  )
}

interface SiteSummaryProps {
  buildings: Building[]
  assets: Asset[]
  /** Only counted. */
  lecs: readonly unknown[]
}

/** What is installed on the site, each kind with the icon the editor uses for it elsewhere, in the tint of its chip on a building tile. It is the body of the tools strip's Installed panel. */
export function SiteSummary({ buildings, assets, lecs }: SiteSummaryProps) {
  const ofType = (type: string) => assets.filter((asset) => asset.asset_type === type)
  const rows: Row[] = [
    { label: 'Solar', value: power(sum(ofType('SOLAR_PV').map((asset) => asset.capacity_kw))), icon: SunWorkbenchIcon, tint: CHIP_COLORS.PV },
    { label: 'Storage', value: energy(sum(ofType('BATTERY').map((asset) => asset.storage_kwh ?? 0))), icon: PeakBatteryIcon, tint: CHIP_COLORS.BESS },
    { label: 'Heat pumps', value: power(sum(ofType('HEAT_PUMP').map((asset) => asset.capacity_kw))), icon: HeatPumpWorkbenchIcon, tint: CHIP_COLORS.HP },
  ]

  return (
    <section aria-label="Installed on this site" className="text-sm">
      <p className={cn(META, 'mb-2')}>
        {buildings.length} {buildings.length === 1 ? 'building' : 'buildings'}
        {lecs.length > 0 && `, ${lecs.length} ${lecs.length === 1 ? 'community' : 'communities'}`}
      </p>
      <Rows rows={rows} />
    </section>
  )
}
