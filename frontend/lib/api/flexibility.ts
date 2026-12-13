import { apiFetch } from '@/lib/api/core'

export type FlexibilityCountry = 'NL' | 'SE' | 'BE'

export interface FlexibilityRegionRequest {
  environment_id: number
  horizon_steps?: number
  dt_hours?: number
  confidence_level?: number
  forecast_sigma_kw?: number | number[] | null
  grid_limit_kw?: number | null
  country_override?: FlexibilityCountry | null
}

export interface AssetFlexibilityContribution {
  asset_id: number
  asset_name: string
  asset_type: string
  building_id: number | null
  capacity_kw: number
  storage_kwh: number | null
  response_time_s: number
  peak_up_kw: number
  peak_down_kw: number
  energy_up_kwh: number
  energy_down_kwh: number
  share_of_up_pct: number
  share_of_down_pct: number
}

export interface FlexibilityRegionResponse {
  environment_id: number
  environment_name: string
  country: FlexibilityCountry
  horizon_steps: number
  dt_hours: number
  confidence_level: number
  asset_count: number
  building_count: number
  p_up_kw: number[]
  p_down_kw: number[]
  e_up_kwh: number[]
  e_down_kwh: number[]
  peak_up_kw: number
  peak_down_kw: number
  total_up_energy_kwh: number
  total_down_energy_kwh: number
  per_asset_contributions: AssetFlexibilityContribution[]
  raw_region: Record<string, unknown>
}

export interface MarketOfferGenerationRequest {
  environment_id: number
  country?: FlexibilityCountry | null
  horizon_steps?: number
  dt_hours?: number
  confidence_level?: number
  forecast_sigma_kw?: number | number[] | null
  grid_limit_kw?: number | null
  products?: string[] | null
  price_eur_mwh?: number[] | null
}

export interface FlexOfferItem {
  product_code: string
  service_key: string
  market_name: string
  operator: string
  eligible: boolean
  eligible_directions: string[]
  ineligibility_reasons: string[]
  min_bid_mw: number
  symmetric_required: boolean
  max_activation_time_s: number
  min_sustained_minutes: number
  offered_up_kw: number
  offered_down_kw: number
  offered_energy_kwh: number
  estimated_revenue_eur: number
  activation_window_steps: number[]
  dispatch_schedule_kw: number[]
}

export interface FlexibilityRegionSummary {
  environment_id: number
  environment_name: string
  country: FlexibilityCountry
  horizon_steps: number
  dt_hours: number
  confidence_level: number
  asset_count: number
  building_count: number
  peak_up_kw: number
  peak_down_kw: number
  total_up_energy_kwh: number
  total_down_energy_kwh: number
  p_up_kw: number[]
  p_down_kw: number[]
  nominal_p_up_kw: number[]
  nominal_p_down_kw: number[]
  e_up_kwh: number[]
  e_down_kwh: number[]
  per_asset_contributions: AssetFlexibilityContribution[]
}

export interface RecommendedStackItem {
  product_code: string
  service_key: string
  market_name: string
  allocated_up_kw: number
  allocated_down_kw: number
  estimated_revenue_eur: number
  rationale: string
}

export interface MarketOffersResponse {
  environment_id: number
  environment_name: string
  country: FlexibilityCountry
  flexibility_region: FlexibilityRegionSummary
  offers: FlexOfferItem[]
  eligible_product_count: number
  total_estimated_revenue_eur: number
  recommended_stack: RecommendedStackItem[]
}

export interface MarketProductRuleItem {
  country: FlexibilityCountry
  product_code: string
  service_key: string
  market_name: string
  operator: string
  min_bid_mw: number
  min_bid_kw: number
  symmetric_required: boolean
  mtu_minutes: number
  max_activation_time_s: number
  min_sustained_minutes: number
  notes: string
}

export interface MarketProductsResponse {
  country: FlexibilityCountry | null
  products: MarketProductRuleItem[]
  by_country: Record<string, MarketProductRuleItem[]>
}

export function computeFlexibilityRegion(
  token: string,
  payload: FlexibilityRegionRequest,
): Promise<FlexibilityRegionResponse> {
  return apiFetch<FlexibilityRegionResponse>('/flexibility/region', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function generateMarketOffers(
  token: string,
  payload: MarketOfferGenerationRequest,
): Promise<MarketOffersResponse> {
  return apiFetch<MarketOffersResponse>('/flexibility/market-offers', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function getFlexibilityProducts(
  token: string,
  country?: FlexibilityCountry,
): Promise<MarketProductsResponse> {
  const query = country ? `?country=${encodeURIComponent(country)}` : ''
  return apiFetch<MarketProductsResponse>(`/flexibility/products${query}`, {
    token,
    cache: 'no-store',
  })
}
