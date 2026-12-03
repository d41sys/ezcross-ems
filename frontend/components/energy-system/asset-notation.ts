import type { Asset } from '@/lib/api'
import { formatEnergy, formatPower } from '@/lib/formatters'

const BADGES: Record<string, string> = {
  SOLAR_PV: 'PV',
  BATTERY: 'BESS',
  HEAT_PUMP: 'HP',
  BOILER: 'Boiler',
  EV_CHARGER: 'EV',
}

/** The short tag an asset carries on a building: `PV`, `BESS`, ... */
export function assetBadge(assetType: string): string | null {
  return BADGES[assetType] ?? null
}

const trimWhole = (text: string) => text.replace('.0 ', ' ')

/** One notation for an asset's size across the editor: `11 kW`, or `200 kWh · 100 kW` for storage. */
export function assetRow(asset: Pick<Asset, 'asset_type' | 'capacity_kw' | 'storage_kwh'>): { label: string; value: string } {
  const label = assetBadge(asset.asset_type) ?? asset.asset_type
  const power = trimWhole(formatPower(asset.capacity_kw))
  if (asset.asset_type === 'BATTERY' && asset.storage_kwh != null) {
    return { label, value: `${trimWhole(formatEnergy(asset.storage_kwh))} · ${power}` }
  }
  return { label, value: power }
}
