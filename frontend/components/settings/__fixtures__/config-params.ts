import type { ConfigParameterRead } from '@/lib/api'

const base = { scope: 'workspace', scope_id: 1, updated_by: 1, updated_at: '2026-09-18T15:42:00Z' }

const configParamsFixture: ConfigParameterRead[] = [
  { ...base, id: 1, key: 'costs.capex_pv_eur_per_kwp', value_json: 780, description: 'Rooftop PV CAPEX (NL 2026 average)' },
  { ...base, id: 2, key: 'costs.capex_bess_eur_per_kwh', value_json: 310, description: 'Li-ion BESS CAPEX incl. inverter' },
  { ...base, id: 3, key: 'costs.discount_rate', value_json: 0.055, description: 'Real discount rate for NPV' },
  { ...base, id: 4, key: 'grid.connection_limit_kw', value_json: 1850, description: 'Contracted group transport capacity' },
  { ...base, id: 5, key: 'grid.allow_export', value_json: true, description: 'Allow feed-in above self-consumption' },
  { ...base, id: 6, key: 'heat_pump.cop_nominal', value_json: 3.4, description: 'Air-source COP at A7/W35' },
  { ...base, id: 7, key: 'market.bidding_zone', value_json: 'NL', description: 'Day-ahead bidding zone' },
  { ...base, id: 8, key: 'market.fcr_enabled', value_json: false, description: 'Offer BESS capacity to FCR' },
]

/** mockApi for `/config` list + PATCH echo. */
export function configApi(params: ConfigParameterRead[] = configParamsFixture) {
  return {
    '/config': (url: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        const key = decodeURIComponent(url.split('/config/')[1] ?? '')
        const body = JSON.parse(String(init.body)) as { value_json: unknown }
        const current = params.find((param) => param.key === key)
        return { ...(current ?? { ...base, id: 99, key, description: null }), value_json: body.value_json }
      }
      return params
    },
  }
}
