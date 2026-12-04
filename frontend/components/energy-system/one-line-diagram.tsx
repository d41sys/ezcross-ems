'use client'

import { useMemo } from 'react'
import { BatteryCharging, Flame, type LucideIcon } from '@/components/ui/solar-icons'
import { Badge, EmptyState, Legend, Text } from '@/components/ui'
import { formatPower } from '@/lib/formatters'

export interface OneLineDiagramAsset {
  id: number
  name: string
  asset_type: string
  capacity_kw: number
  /** Optional live power flow value in kW (positive = import/charge, negative = export/discharge) */
  power_kw?: number
}

interface DispatchData {
  pv_kw: number
  battery_charge_kw: number
  battery_discharge_kw: number
  grid_import_kw: number
  grid_export_kw: number
  battery_soc: number
}

interface Props {
  assets: OneLineDiagramAsset[]
  /** Total building load in kW (optional) */
  loadKw?: number
  /** Grid import/export in kW (positive = import, negative = export) */
  gridKw?: number
  /** Optional optimization dispatch values to overlay on the diagram */
  dispatchData?: DispatchData
}

// ─── Asset display config ─────────────────────────────────────────────────────
interface AssetDisplay {
  label: string
  /** Token colour (CSS var) for the branch cell. */
  color: string
  abbreviation: string
  icon?: LucideIcon
}

const ASSET_CONFIG: Record<string, AssetDisplay> = {
  SOLAR_PV:      { label: 'PV',     color: 'var(--node-pv)',        abbreviation: 'PV' },
  BATTERY:       { label: 'BESS',   color: 'var(--node-bess)',      abbreviation: 'BESS', icon: BatteryCharging },
  EV_CHARGER:    { label: 'EV',     color: 'var(--status-violet)',  abbreviation: 'EV' },
  HEAT_PUMP:     { label: 'HP',     color: 'var(--node-heat-pump)', abbreviation: 'HP' },
  CHP:           { label: 'CHP',    color: 'var(--status-orange)',  abbreviation: 'CHP' },
  BOILER:        { label: 'Boiler', color: 'var(--node-boiler)',    abbreviation: 'BLR', icon: Flame },
  SOLAR_THERMAL: { label: 'Sol-T',  color: 'var(--entity-lec)',     abbreviation: 'ST' },
}

const FALLBACK_COLOR = 'var(--node-grid)'

/** Tinted fill for a token colour. */
function tint(color: string, pct: number): string {
  return `color-mix(in srgb, ${color} ${pct}%, transparent)`
}

function ArrowRight({ color = 'var(--text-muted)' }: { color?: string }) {
  return (
    <svg width="28" height="16" viewBox="0 0 28 16" aria-hidden="true">
      <line x1="0" y1="8" x2="20" y2="8" stroke={color} strokeWidth="1.5" />
      <polyline points="14,3 20,8 14,13" fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  )
}

function BusBar() {
  return (
    <div className="flex flex-col items-center gap-1" aria-hidden="true">
      <div className="h-16 w-0.5 bg-(--text-muted)" />
      <div className="h-1 w-24 rounded-full bg-(--text-muted)" title="AC bus" />
      <div className="h-16 w-0.5 bg-(--text-muted)" />
    </div>
  )
}

/** Signed flow label: import/charge = info, export/discharge = success. */
function FlowValue({ kw, inbound, arrow, label }: { kw: number; inbound: boolean; arrow: string; label?: string }) {
  return (
    <Text
      size="sm"
      weight="semibold"
      mono
      className={inbound ? 'text-(--info-foreground)' : 'text-(--success-foreground)'}
      aria-label={label}
    >
      {arrow} {formatPower(Math.abs(kw))}
    </Text>
  )
}

interface AssetBranchProps {
  asset: OneLineDiagramAsset
  dispatchData?: DispatchData
}

/** Single asset branch hanging off the bus */
function AssetBranch({ asset, dispatchData }: AssetBranchProps) {
  const cfg: AssetDisplay = ASSET_CONFIG[asset.asset_type] ?? { label: asset.asset_type, color: FALLBACK_COLOR, abbreviation: '?' }
  const Icon = cfg.icon
  const flow = asset.power_kw

  // Derive dispatch-based values for battery assets
  const isBattery = asset.asset_type === 'BATTERY'
  const batteryNetKw = dispatchData
    ? dispatchData.battery_charge_kw - dispatchData.battery_discharge_kw
    : undefined
  const effectiveFlow = isBattery && dispatchData !== undefined ? batteryNetKw : flow

  // Determine battery direction: positive net = charging (↑), negative net = discharging (↓)
  const batteryDirection = batteryNetKw !== undefined
    ? (batteryNetKw >= 0 ? '↑' : '↓')
    : undefined

  const soc = isBattery && dispatchData ? dispatchData.battery_soc : undefined

  return (
    <div className="flex flex-col items-center gap-1">
      {/* Connecting line */}
      <div className="h-5 w-0.5 bg-(--text-muted)" aria-hidden="true" />
      {/* Asset cell */}
      <div
        className="flex min-w-[64px] flex-col items-center justify-center rounded-lg border-2 p-2 text-center"
        style={{ borderColor: cfg.color, backgroundColor: tint(cfg.color, 10) }}
        title={`${asset.name} — ${formatPower(asset.capacity_kw)} rated`}
      >
        {Icon ? (
          <Icon className="size-4" style={{ color: cfg.color }} aria-label={cfg.label} />
        ) : (
          <Text size="base" weight="bold" mono style={{ color: cfg.color }}>
            {cfg.abbreviation}
          </Text>
        )}
        <Text size="sm" weight="medium" tone="soft" className="mt-0.5 leading-tight">
          {asset.name.length > 10 ? asset.name.slice(0, 9) + '…' : asset.name}
        </Text>
        <Text size="sm" mono tone="soft">
          {formatPower(asset.capacity_kw)}
        </Text>
      </div>
      {/* Battery directional arrow + dispatch value */}
      {isBattery && batteryDirection !== undefined && effectiveFlow !== undefined && (
        <FlowValue
          kw={batteryNetKw!}
          inbound={batteryNetKw! >= 0}
          arrow={batteryDirection}
          label={`Battery ${batteryNetKw! >= 0 ? 'charging' : 'discharging'} at ${formatPower(Math.abs(effectiveFlow))}`}
        />
      )}
      {/* Battery SoC pill */}
      {soc !== undefined && (
        <Badge variant="info" size="sm" mono aria-label={`Battery state of charge ${soc.toFixed(0)}%`}>
          SoC {soc.toFixed(0)}%
        </Badge>
      )}
      {/* Live power overlay (non-battery assets) */}
      {!isBattery && flow !== undefined && (
        <FlowValue
          kw={flow}
          inbound={flow >= 0}
          arrow={flow >= 0 ? '↑' : '↓'}
          label={`${flow >= 0 ? 'importing' : 'exporting'} ${formatPower(Math.abs(flow))}`}
        />
      )}
    </div>
  )
}

/**
 * One-line diagram: Grid → Meter → Bus → [Assets] → Load
 *
 * A simplified single-line electrical diagram showing power flow.
 * Use `power_kw` on each asset for live overlays, or `dispatchData` for
 * optimization-result overlays (battery direction arrow, SoC pill, grid flow).
 */
export function OneLineDiagram({ assets, loadKw, gridKw, dispatchData }: Props) {
  const visibleAssets = useMemo(() => assets.slice(0, 8), [assets]) // cap at 8 for layout

  // Prefer dispatchData grid values over the generic gridKw prop
  const effectiveGridKw = dispatchData !== undefined
    ? dispatchData.grid_import_kw - dispatchData.grid_export_kw
    : gridKw

  const gridColor = effectiveGridKw !== undefined
    ? (effectiveGridKw > 0 ? 'var(--info-solid)' : 'var(--success-solid)') // import / export
    : FALLBACK_COLOR

  return (
    <figure
      aria-label="One-line electrical diagram"
      className="w-full overflow-x-auto rounded-lg border border-(--border-default) bg-(--surface-bg) p-5"
    >
      <Text as="figcaption" variant="eyebrow" tone="muted" className="mb-4">
        One-line diagram
      </Text>
      {/* Main horizontal line: Grid → Meter → Bus → Load */}
      <div className="mx-auto flex w-fit min-w-max items-center gap-0">

        {/* Grid node */}
        <div className="flex flex-col items-center gap-1">
          <Text
            as="div"
            variant="eyebrow"
            weight="bold"
            className="flex h-12 w-12 items-center justify-center rounded-full border-2"
            style={{ borderColor: gridColor, color: gridColor, backgroundColor: tint(gridColor, 8) }}
            title="Utility grid"
            aria-label={`Grid ${effectiveGridKw !== undefined ? (effectiveGridKw > 0 ? 'import' : 'export') + ' ' + formatPower(Math.abs(effectiveGridKw)) : ''}`}
          >
            GRID
          </Text>
          {effectiveGridKw !== undefined && (
            <FlowValue kw={effectiveGridKw} inbound={effectiveGridKw > 0} arrow={effectiveGridKw > 0 ? '↓' : '↑'} />
          )}
        </div>

        <ArrowRight color={gridColor} />

        {/* Meter */}
        <Text
          as="div"
          size="sm"
          weight="bold"
          mono
          tone="muted"
          className="flex h-9 w-9 items-center justify-center rounded-md border-2 border-(--border-subtle) bg-(--surface-bg)"
          title="Smart meter"
          aria-label="Smart meter"
        >
          kWh
        </Text>

        <ArrowRight />

        {/* Bus bar (vertical) + hanging asset branches */}
        <div className="flex flex-col items-center">
          {/* Asset row above bus */}
          {visibleAssets.length > 0 ? (
            <div className="flex items-end gap-3 pb-1">
              {visibleAssets.map((a) => (
                <AssetBranch key={a.id} asset={a} dispatchData={dispatchData} />
              ))}
            </div>
          ) : (
            <div className="flex h-16 items-end pb-1">
              <EmptyState size="compact" icon={null} title="No assets" />
            </div>
          )}
          <BusBar />
        </div>

        <ArrowRight />

        {/* Load node */}
        <div className="flex flex-col items-center gap-1">
          <Text
            as="div"
            variant="eyebrow"
            weight="bold"
            tone="warning"
            className="flex h-12 w-16 items-center justify-center rounded-lg border-2 border-(--warning-border) bg-(--warning-surface)"
            title="Building load"
            aria-label={`Building load${loadKw !== undefined ? ' ' + formatPower(loadKw) : ''}`}
          >
            LOAD
          </Text>
          {loadKw !== undefined && (
            <Text size="sm" weight="semibold" mono tone="warning">
              {formatPower(loadKw)}
            </Text>
          )}
        </div>
      </div>
      {/* Legend */}
      <Legend
        items={Object.entries(ASSET_CONFIG)
          .filter(([type]) => assets.some((a) => a.asset_type === type))
          .map(([, cfg]) => ({
            label: cfg.label,
            color: cfg.color,
            shape: 'dot' as const,
          }))}
        className="mt-4"
        aria-label="Legend"
      />
    </figure>
  )
}
