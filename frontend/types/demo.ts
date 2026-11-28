interface DemoAsset {
  type: string
  capacity_kw: number
  count: number
}

interface DemoKPIs {
  self_consumption: number
  co2_reduction_tonnes_yr: number
  flexibility_mw: number
}

export interface DemoSite {
  id: number
  name: string
  country: 'NL' | 'SE' | 'BE'
  city: string
  latitude: number
  longitude: number
  site_type: string
  description: string | null
  assets: DemoAsset[] | null
  kpis: DemoKPIs | null
}
