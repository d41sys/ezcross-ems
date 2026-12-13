import { apiFetch } from '@/lib/api/core'

export type TariffCountry = 'NL' | 'SE' | 'BE'

export type TariffType =
  | 'tou_windows'
  | 'dynamic_strip'
  | 'be_vreg'
  | 'se_effektavgift'
  | 'nl_kwmax'

export interface TariffWindowRule {
  label: string
  start_hour: number
  end_hour: number
  rate_eur_per_kwh: number
  days_of_week?: number[]
  months?: number[]
}

export interface TariffProfileConfig {
  base_rate_eur_per_kwh?: number
  windows?: TariffWindowRule[]
  seasonal_multipliers?: Record<string, number>
  timestamps?: string[]
  import_prices_eur_per_kwh?: number[]
  export_prices_eur_per_kwh?: number[]
  row_count?: number
  price_unit_detected?: 'eur_per_kwh' | 'eur_per_mwh'
  min_billing_peak_kw?: number
  capacity_rate_eur_per_kw_year?: number
  capacity_rate_eur_per_kw_month?: number
  top_k?: number
  distinct_days?: boolean
  off_peak_weight?: number
  off_peak_hours?: number[]
  contracted_kw?: number
  overshoot_rate_eur_per_kw?: number
  overshoot_mode?: 'annual' | 'monthly'
  saldering_ratio?: number
  terugleverkosten_eur_per_kwh?: number
  terugleverkosten_basis?: 'total_export' | 'unnetted_export'
  energy_tax_eur_per_kwh?: number
  vat_rate?: number
  [key: string]: unknown
}

export interface TariffProfile {
  id: number
  user_id: number
  workspace_id: number | null
  name: string
  country: TariffCountry
  tariff_type: TariffType
  currency: string
  demand_charge_eur_per_kw: number
  fixed_monthly_eur: number
  feed_in_eur_per_kwh: number
  config_json: TariffProfileConfig
  created_at: string
  updated_at: string
}

export interface TariffProfileCreateInput {
  name: string
  country: TariffCountry
  tariff_type: TariffType
  currency?: string
  demand_charge_eur_per_kw?: number
  fixed_monthly_eur?: number
  feed_in_eur_per_kwh?: number
  workspace_id?: number | null
  config_json?: TariffProfileConfig
}

export interface TariffProfileUpdateInput {
  name?: string
  country?: TariffCountry
  tariff_type?: TariffType
  currency?: string
  demand_charge_eur_per_kw?: number
  fixed_monthly_eur?: number
  feed_in_eur_per_kwh?: number
  config_json?: TariffProfileConfig
}

export interface TariffCsvImportInput {
  name: string
  country: TariffCountry
  csv_content: string
  demand_charge_eur_per_kw?: number
  fixed_monthly_eur?: number
  feed_in_eur_per_kwh?: number
  workspace_id?: number | null
}

export interface TariffCsvImportResponse {
  tariff: TariffProfile
  row_count: number
  min_price_eur_per_kwh: number
  max_price_eur_per_kwh: number
  mean_price_eur_per_kwh: number
  price_unit_detected: 'eur_per_kwh' | 'eur_per_mwh'
  has_export_prices: boolean
}

export interface TariffBillEvaluateInput {
  import_kw: number[]
  export_kw?: number[]
  dt_hours?: number
  month_indices?: number[]
}

export interface TariffBillResult {
  tariff_id: number
  tariff_name: string
  country: TariffCountry
  tariff_type: TariffType
  currency: string
  steps: number
  dt_hours: number
  total_import_kwh: number
  total_export_kwh: number
  peak_import_kw: number
  billed_peak_kw: number
  energy_cost_eur: number
  capacity_peak_cost_eur: number
  fixed_cost_eur: number
  tax_levy_eur: number
  export_revenue_eur: number
  subtotal_eur: number
  vat_rate: number
  vat_eur: number
  total_bill_eur: number
  effective_import_rate_eur_per_kwh: number
  reconciled: boolean
  detail: Record<string, unknown>
}

export interface TariffBillCompareInput {
  baseline_import_kw: number[]
  controlled_import_kw: number[]
  baseline_export_kw?: number[]
  controlled_export_kw?: number[]
  dt_hours?: number
  month_indices?: number[]
}

export interface TariffBillCompareResult {
  tariff_id: number
  tariff_name: string
  country: TariffCountry
  tariff_type: TariffType
  currency: string
  steps: number
  dt_hours: number
  baseline: TariffBillResult
  controlled: TariffBillResult
  peak_demand_reduction_kw: number
  peak_demand_reduction_pct: number
  billed_peak_reduction_kw: number
  energy_cost_delta_eur: number
  capacity_charge_savings_eur: number
  feed_in_delta_eur: number
  energy_arbitrage_savings_eur: number
  tax_levy_savings_eur: number
  vat_savings_eur: number
  total_savings_eur: number
  total_savings_pct: number
  reconciled: boolean
}

export async function getTariffs(
  token: string,
  workspaceId?: number,
): Promise<TariffProfile[]> {
  const qs = workspaceId ? `?workspace_id=${workspaceId}` : ''
  return apiFetch<TariffProfile[]>(`/tariffs${qs}`, { token })
}

export async function getTariff(id: number, token: string): Promise<TariffProfile> {
  return apiFetch<TariffProfile>(`/tariffs/${id}`, { token })
}

export async function createTariff(
  payload: TariffProfileCreateInput,
  token: string,
): Promise<TariffProfile> {
  return apiFetch<TariffProfile>('/tariffs', {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}

export async function updateTariff(
  id: number,
  payload: TariffProfileUpdateInput,
  token: string,
): Promise<TariffProfile> {
  return apiFetch<TariffProfile>(`/tariffs/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
    token,
  })
}

export async function deleteTariff(id: number, token: string): Promise<void> {
  await apiFetch<void>(`/tariffs/${id}`, {
    method: 'DELETE',
    token,
  })
}

export async function importTariffCsv(
  payload: TariffCsvImportInput,
  token: string,
): Promise<TariffCsvImportResponse> {
  return apiFetch<TariffCsvImportResponse>('/tariffs/import-csv', {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}

export async function importTariffCsvFile(
  file: File,
  meta: {
    name: string
    country: TariffCountry
    demand_charge_eur_per_kw?: number
    fixed_monthly_eur?: number
    feed_in_eur_per_kwh?: number
    workspace_id?: number
  },
  token: string,
): Promise<TariffCsvImportResponse> {
  const form = new FormData()
  form.append('file', file)
  form.append('name', meta.name)
  form.append('country', meta.country)
  if (meta.demand_charge_eur_per_kw !== undefined) {
    form.append('demand_charge_eur_per_kw', String(meta.demand_charge_eur_per_kw))
  }
  if (meta.fixed_monthly_eur !== undefined) {
    form.append('fixed_monthly_eur', String(meta.fixed_monthly_eur))
  }
  if (meta.feed_in_eur_per_kwh !== undefined) {
    form.append('feed_in_eur_per_kwh', String(meta.feed_in_eur_per_kwh))
  }
  if (meta.workspace_id !== undefined) {
    form.append('workspace_id', String(meta.workspace_id))
  }
  return apiFetch<TariffCsvImportResponse>('/tariffs/import-csv', {
    method: 'POST',
    body: form,
    token,
  })
}

export async function evaluateTariffBill(
  id: number,
  payload: TariffBillEvaluateInput,
  token: string,
): Promise<TariffBillResult> {
  return apiFetch<TariffBillResult>(`/tariffs/${id}/evaluate`, {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}

export async function compareTariffBill(
  id: number,
  payload: TariffBillCompareInput,
  token: string,
): Promise<TariffBillCompareResult> {
  return apiFetch<TariffBillCompareResult>(`/tariffs/${id}/compare`, {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}
