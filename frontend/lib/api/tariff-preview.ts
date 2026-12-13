import { apiFetch } from '@/lib/api/core'

export interface DailyTariffPreview {
  hours: number[]
  import_prices: number[]
  export_price: number
  peak_hours: number[]
  shoulder_hours: number[]
  offpeak_hours: number[]
  currency: string
  country: string
}

export async function getTariffPreview(
  country: string,
  token?: string,
): Promise<DailyTariffPreview> {
  return apiFetch<DailyTariffPreview>(`/tariffs/${encodeURIComponent(country)}/preview`, {
    token,
  })
}
