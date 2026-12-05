import { BatteryCharging, Flame, SolarPanel, ThermometerSun, UtilityPole, Zap, type LucideIcon } from '@/components/ui/solar-icons'
import type { Asset } from '@/lib/api/environments'
import { formatEnergy, formatNumber, formatPercent, formatPower } from '@/lib/formatters'

/** One visible energy asset around the building in the 3D preview. */
export type SiteAssetKind = 'pv' | 'battery' | 'heatPump' | 'boiler' | 'evCharger' | 'grid'

/** Energy carrier of the asset (badge on the hover card, dot on the chip, glow colour). */
export type EnergyCarrier = 'electricity' | 'heat'

export interface SiteAsset {
  id: string
  kind: SiteAssetKind
  name: string
  capacityKw: number | null
  storageKwh: number | null
  efficiency: number | null
}

export interface SiteAssetMeta {
  /** Full name, used in accessible names and the hover card. */
  label: string
  /** Chip label: PV, BESS, HP, EV, Grid, Boiler. */
  short: string
  icon: LucideIcon
  carrier: EnergyCarrier
}

export const SITE_ASSET_META: Record<SiteAssetKind, SiteAssetMeta> = {
  pv: { label: 'Solar PV', short: 'PV', icon: SolarPanel, carrier: 'electricity' },
  battery: { label: 'Battery', short: 'BESS', icon: BatteryCharging, carrier: 'electricity' },
  heatPump: { label: 'Heat pump', short: 'HP', icon: ThermometerSun, carrier: 'heat' },
  boiler: { label: 'Boiler', short: 'Boiler', icon: Flame, carrier: 'heat' },
  evCharger: { label: 'EV charger', short: 'EV', icon: Zap, carrier: 'electricity' },
  grid: { label: 'Grid connection', short: 'Grid', icon: UtilityPole, carrier: 'electricity' },
}

/**
 * Heat-pump COP from the stored `efficiency`. The API stores the COP scaled by
 * 1/10 (0.35 → COP 3.5); values above 1 are already a COP.
 */
export function heatPumpCop(efficiency: number): number {
  return efficiency <= 1 ? efficiency * 10 : efficiency
}

/** Display order: generation, storage, heat, loads, grid. */
const SITE_ASSET_ORDER: readonly SiteAssetKind[] = ['pv', 'battery', 'heatPump', 'boiler', 'evCharger', 'grid']

const KIND_BY_ASSET_TYPE: Record<string, SiteAssetKind> = {
  SOLAR_PV: 'pv',
  BATTERY: 'battery',
  HEAT_PUMP: 'heatPump',
  BOILER: 'boiler',
  EV_CHARGER: 'evCharger',
}

/** The site-asset view of one API asset (null for types the site does not draw). */
export function siteAssetFromApi(asset: Asset): SiteAsset | null {
  const kind = KIND_BY_ASSET_TYPE[asset.asset_type.toUpperCase()]
  if (!kind) return null
  return {
    id: kind,
    kind,
    name: asset.name || SITE_ASSET_META[kind].label,
    capacityKw: asset.capacity_kw,
    storageKwh: asset.storage_kwh,
    efficiency: asset.efficiency,
  }
}

export interface SiteAssetsQuery {
  /** Assets from the API; when given, the boolean flags are ignored. */
  assets?: readonly Asset[]
  hasPV?: boolean
  hasBattery?: boolean
  hasHP?: boolean
  hasEV?: boolean
  hasBoiler?: boolean
  /** Adds the grid connection (transmission pylon); defaults to true. */
  gridConnected?: boolean
}

/**
 * One scene object per asset kind (several assets of the same kind share one
 * object and sum their capacity), plus the grid connection when connected.
 */
export function buildSiteAssets({
  assets,
  hasPV = false,
  hasBattery = false,
  hasHP = false,
  hasEV = false,
  hasBoiler = false,
  gridConnected = true,
}: SiteAssetsQuery): SiteAsset[] {
  const byKind = new Map<SiteAssetKind, SiteAsset>()

  if (assets) {
    for (const asset of assets) {
      const site = siteAssetFromApi(asset)
      if (!site) continue
      const existing = byKind.get(site.kind)
      if (existing) {
        existing.name = SITE_ASSET_META[site.kind].label
        existing.capacityKw = (existing.capacityKw ?? 0) + asset.capacity_kw
        existing.storageKwh = asset.storage_kwh == null ? existing.storageKwh : (existing.storageKwh ?? 0) + asset.storage_kwh
      } else {
        byKind.set(site.kind, site)
      }
    }
  } else {
    const flags: [SiteAssetKind, boolean][] = [
      ['pv', hasPV],
      ['battery', hasBattery],
      ['heatPump', hasHP],
      ['boiler', hasBoiler],
      ['evCharger', hasEV],
    ]
    for (const [kind, on] of flags) {
      if (on) byKind.set(kind, { id: kind, kind, name: SITE_ASSET_META[kind].label, capacityKw: null, storageKwh: null, efficiency: null })
    }
  }

  if (gridConnected) {
    byKind.set('grid', { id: 'grid', kind: 'grid', name: 'Grid connection', capacityKw: null, storageKwh: null, efficiency: null })
  }

  return SITE_ASSET_ORDER.flatMap((kind) => {
    const asset = byKind.get(kind)
    return asset ? [asset] : []
  })
}

/** Key figures for the hover card and the asset list (only the ones the asset has). */
export function siteAssetFigures(asset: SiteAsset): { label: string; value: string }[] {
  const figures: { label: string; value: string }[] = []
  if (asset.capacityKw != null) {
    figures.push({ label: asset.kind === 'pv' ? 'Peak' : 'Capacity', value: formatPower(asset.capacityKw) })
  }
  if (asset.storageKwh != null) figures.push({ label: 'Storage', value: formatEnergy(asset.storageKwh) })
  if (asset.efficiency != null) {
    figures.push(
      asset.kind === 'heatPump'
        ? { label: 'COP', value: formatNumber(heatPumpCop(asset.efficiency), 1) }
        : { label: 'Efficiency', value: formatPercent(asset.efficiency <= 1 ? asset.efficiency * 100 : asset.efficiency) }
    )
  }
  return figures
}

/** Accessible description: full name then each figure, e.g. "Battery, capacity 80 kW, storage 160 kWh". */
export function describeSiteAsset(asset: SiteAsset): string {
  const figures = siteAssetFigures(asset).map((f) => `${f.label === 'COP' ? f.label : f.label.toLowerCase()} ${f.value}`)
  return [asset.name, ...figures].join(', ')
}
