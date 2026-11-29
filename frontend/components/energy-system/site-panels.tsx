'use client'

import { BarChart3, BatteryCharging, Download, PanelsTopLeft, Play, SolarPanel, ThermometerSun, TriangleAlert, X, type LucideIcon } from 'lucide-react'
import type { Asset, Building, EnvironmentRun, LEC } from '@/lib/api'
import { Button, Card } from '@/components/ui'
import { BUILDING_TYPES } from '@/lib/constants'
import { formatDateTime } from '@/lib/formatters'
import { cn, formatArea, formatEnergy, formatPower } from '@/lib/utils'
import { CHIP_COLORS } from './nodes/building-node'

// Floating panels declare elevation once: the float hairline ring and no border of their own.
const FLOATING = 'border-transparent'
const HEADING = 'text-sm font-semibold'
const META = 'text-xs text-(--text-muted)'
const SECTION = 'border-t border-(--border-default) pt-3.5'

const BUILDING_TYPE_LABEL: Record<string, string> = Object.fromEntries(BUILDING_TYPES.map((type) => [type.value, type.label]))

// The shared formatters always print one decimal; a whole number reads better in a narrow panel.
const power = (kw: number) => formatPower(kw).replace('.0 ', ' ')
const energy = (kwh: number) => formatEnergy(kwh).replace('.0 ', ' ')

/** How an asset type reads in a panel: its label, the swatch that ties it to the canvas, and its headline size. */
const ASSET_KIND: Record<string, { label: string; swatch: string; size: (asset: Asset) => string }> = {
  SOLAR_PV: { label: 'Solar', swatch: 'bg-(--accent-solar)', size: (asset) => power(asset.capacity_kw) },
  BATTERY: {
    label: 'Storage',
    swatch: 'bg-(--interactive-primary-bg)',
    size: (asset) => (asset.storage_kwh ? `${energy(asset.storage_kwh)} · ${power(asset.capacity_kw)}` : power(asset.capacity_kw)),
  },
  HEAT_PUMP: { label: 'Heat pump', swatch: 'bg-(--text-muted)', size: (asset) => power(asset.capacity_kw) },
}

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
  icon?: LucideIcon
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
    { label: 'Solar', value: power(sum(ofType('SOLAR_PV').map((asset) => asset.capacity_kw))), icon: SolarPanel, tint: CHIP_COLORS.PV },
    { label: 'Storage', value: energy(sum(ofType('BATTERY').map((asset) => asset.storage_kwh ?? 0))), icon: BatteryCharging, tint: CHIP_COLORS.BESS },
    { label: 'Heat pumps', value: power(sum(ofType('HEAT_PUMP').map((asset) => asset.capacity_kw))), icon: ThermometerSun, tint: CHIP_COLORS.HP },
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

const RUN_STATUS_LABEL: Record<EnvironmentRun['status'], string> = {
  QUEUED: 'Queued',
  PENDING: 'Pending',
  RUNNING: 'Running',
  COMPLETED: 'Completed',
  FAILED: 'Failed',
}

function ActionButton({ icon: Icon, label, variant = 'ghost', onClick }: { icon: LucideIcon; label: string; variant?: 'outline' | 'ghost'; onClick: () => void }) {
  return (
    <Button variant={variant} size="sm" onClick={onClick}>
      <Icon aria-hidden="true" />
      {label}
    </Button>
  )
}

interface BuildingInspectorProps {
  building: Building
  /** Assets of this building only. */
  assets: Asset[]
  /** The energy community this building belongs to, if any. */
  lec: Pick<LEC, 'name' | 'transformer_capacity_kw'> | null
  /** Runs of the whole environment, newest first. */
  runs: EnvironmentRun[]
  className?: string
  onClose: () => void
  onOpenDetails: () => void
  onRun: () => void
  onCompare: () => void
  onExport: () => void
}

/** The selected building: what it is, what is installed on it, and the environment's latest runs. */
export function BuildingInspector({ building, assets, lec, runs, className, onClose, onOpenDetails, onRun, onCompare, onExport }: BuildingInspectorProps) {
  const typeLabel = BUILDING_TYPE_LABEL[building.building_type] ?? building.building_type
  const facts: Row[] = [
    building.electricity_demand_kwh_m2_yr != null && { label: 'Electricity demand', value: `${building.electricity_demand_kwh_m2_yr} kWh/m² a year` },
    building.heating_demand_kwh_m2_yr != null && { label: 'Heating demand', value: `${building.heating_demand_kwh_m2_yr} kWh/m² a year` },
    building.construction_year != null && { label: 'Built', value: String(building.construction_year) },
    lec && { label: 'Transformer', value: power(lec.transformer_capacity_kw) },
  ].filter((row): row is Row => Boolean(row))

  return (
    <Card as="section" shadow aria-label={`${building.name} details`} className={cn(FLOATING, 'look-scroll w-full text-sm', className)}>
      <div className="flex flex-col gap-3.5 p-3.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-lg font-semibold leading-tight">{building.name}</h2>
            <p className={cn(META, 'mt-0.5')}>
              {typeLabel} · {formatArea(building.floor_area_m2)} · {building.num_floors} {building.num_floors === 1 ? 'floor' : 'floors'}
            </p>
            <p className="mt-2 flex items-center gap-1.5 text-xs font-medium">
              <span aria-hidden="true" className={cn('size-1.5 rounded-full', lec ? 'bg-(--success-solid)' : 'bg-(--text-muted)')} />
              {lec ? `In ${lec.name}` : 'Not in an energy community'}
            </p>
          </div>
          <Button variant="ghost" size="icon" className="-mt-1 -mr-1 shrink-0" aria-label="Close details" onClick={onClose}>
            <X aria-hidden="true" />
          </Button>
        </div>

        <div className="flex flex-wrap gap-1">
          {/* A run covers the whole site, not this building: the label says so. Outline, so Publish stays the one green action. */}
          <ActionButton icon={Play} label="Run site" variant="outline" onClick={onRun} />
          <ActionButton icon={PanelsTopLeft} label="Details" onClick={onOpenDetails} />
          <ActionButton icon={BarChart3} label="Compare" onClick={onCompare} />
          <ActionButton icon={Download} label="Export" onClick={onExport} />
        </div>

        <div className={SECTION}>
          <h3 className={cn(HEADING, 'mb-2')}>Assets</h3>
          {assets.length === 0 ? (
            <p className={META}>Nothing installed yet. Open Details to add solar, storage or a heat pump.</p>
          ) : (
            <Rows
              rows={assets.map((asset) => {
                const kind = ASSET_KIND[asset.asset_type]
                return { label: asset.name, value: kind ? kind.size(asset) : power(asset.capacity_kw), swatch: kind?.swatch ?? 'bg-(--border-default)' }
              })}
            />
          )}
        </div>

        {facts.length > 0 && (
          <div className={SECTION}>
            <Rows rows={facts} />
          </div>
        )}

        <div className={SECTION}>
          <h3 className={HEADING}>Environment runs</h3>
          {runs.length === 0 ? (
            <p className={cn(META, 'mt-2')}>No runs yet. Run site starts the first one.</p>
          ) : (
            <ul className="mt-2 flex flex-col gap-2.5">
              {runs.slice(0, 3).map((run) => (
                <li key={run.id}>
                  <div className="flex justify-between gap-3">
                    <span className="truncate font-medium">{run.algorithm}</span>
                    <span className={cn('flex shrink-0 items-center gap-1', run.status === 'FAILED' && 'font-medium text-(--danger-foreground)')}>
                      {run.status === 'FAILED' && <TriangleAlert className="size-3" aria-hidden="true" />}
                      {RUN_STATUS_LABEL[run.status]}
                    </span>
                  </div>
                  <div className={cn(META, 'tabular-nums')}>
                    R-{run.id} · {formatDateTime(run.created_at)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  )
}
