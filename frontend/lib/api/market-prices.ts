import { apiFetch } from '@/lib/api/core'
import type { Dataset } from '@/lib/api/datasets'

export type DayAheadPriceResolution = 15 | 60

export interface BiddingZone {
  code: string
  name: string
  country: string
  eic: string
  currency: string
  default_resolution_minutes: number
}

export interface DayAheadPricePoint {
  timestamp: string
  price_eur_mwh: number
  price_eur_kwh: number
}

export interface DayAheadPriceSummary {
  mean_eur_mwh: number
  min_eur_mwh: number
  max_eur_mwh: number
  peak_spread_eur_mwh: number
  negative_price_steps: number
  step_count: number
}

export interface DayAheadPriceSeries {
  zone: string
  country: string
  currency: string
  start_date: string
  end_date: string
  resolution_minutes: DayAheadPriceResolution
  native_resolution_minutes: number
  source: string
  cached: boolean
  summary: DayAheadPriceSummary
  points: DayAheadPricePoint[]
}

export interface GetDayAheadPricesParams {
  zone: string
  startDate: string
  endDate: string
  resolutionMinutes?: DayAheadPriceResolution
}

export interface SaveTariffDatasetRequest {
  zone: string
  start_date: string
  end_date: string
  resolution_minutes?: DayAheadPriceResolution
  name?: string
  workspace_id?: number
}

export interface SaveTariffDatasetResponse {
  dataset: Dataset
  zone: string
  resolution_minutes: DayAheadPriceResolution
  native_resolution_minutes: number
  step_count: number
  source: string
  cached: boolean
}

export async function getBiddingZones(token: string): Promise<BiddingZone[]> {
  return apiFetch<BiddingZone[]>('/market-prices/zones', { token })
}

export async function getDayAheadPrices(
  params: GetDayAheadPricesParams,
  token: string,
): Promise<DayAheadPriceSeries> {
  const search = new URLSearchParams({
    zone: params.zone,
    start_date: params.startDate,
    end_date: params.endDate,
    resolution_minutes: String(params.resolutionMinutes ?? 15),
  })
  return apiFetch<DayAheadPriceSeries>(`/market-prices/day-ahead?${search.toString()}`, {
    token,
  })
}

export async function saveDayAheadAsTariffDataset(
  payload: SaveTariffDatasetRequest,
  token: string,
): Promise<SaveTariffDatasetResponse> {
  return apiFetch<SaveTariffDatasetResponse>('/market-prices/day-ahead/save-dataset', {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}
