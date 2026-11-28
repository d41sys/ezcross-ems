import type { DemoSite } from '@/types/demo'

export const demoSites: DemoSite[] = [
  {
    id: 1,
    name: 'Amsterdam-Noord LEC',
    country: 'NL',
    city: 'Amsterdam',
    latitude: 52.4,
    longitude: 4.92,
    site_type: 'District',
    description: 'Mixed residential/office district with a shared 1 MWh community battery and rooftop PV across 14 buildings.',
    assets: [
      { type: 'solar_pv', capacity_kw: 450, count: 14 },
      { type: 'battery', capacity_kw: 500, count: 1 },
      { type: 'heat_pump', capacity_kw: 320, count: 14 },
      { type: 'ev_charger', capacity_kw: 132, count: 12 },
    ],
    kpis: { self_consumption: 71, co2_reduction_tonnes_yr: 142, flexibility_mw: 1.2 },
  },
  {
    id: 2,
    name: 'Eindhoven Strijp-S',
    country: 'NL',
    city: 'Eindhoven',
    latitude: 51.45,
    longitude: 5.46,
    site_type: 'Energy hub',
    description: 'Industrial heritage site repurposed as a multi-carrier energy hub with CHP and district heating.',
    assets: [
      { type: 'chp', capacity_kw: 1600, count: 1 },
      { type: 'solar_pv', capacity_kw: 820, count: 6 },
      { type: 'grid', capacity_kw: 2500, count: 1 },
    ],
    kpis: { self_consumption: 64, co2_reduction_tonnes_yr: 188, flexibility_mw: 2.6 },
  },
  {
    id: 3,
    name: 'Uppsala Solby',
    country: 'SE',
    city: 'Uppsala',
    latitude: 59.86,
    longitude: 17.64,
    site_type: 'Residential',
    description: 'Cold-climate housing cooperative with ground-source heat pumps and seasonal thermal storage.',
    assets: [
      { type: 'heat_pump', capacity_kw: 640, count: 32 },
      { type: 'solar_pv', capacity_kw: 280, count: 8 },
      { type: 'wind', capacity_kw: 2000, count: 1 },
    ],
    kpis: { self_consumption: 58, co2_reduction_tonnes_yr: 96, flexibility_mw: 0.9 },
  },
  {
    id: 4,
    name: 'Gent Energiehaven',
    country: 'BE',
    city: 'Gent',
    latitude: 51.05,
    longitude: 3.72,
    site_type: 'Port',
    description: null,
    assets: [
      { type: 'battery', capacity_kw: 2000, count: 2 },
      { type: 'solar_pv', capacity_kw: 1250, count: 3 },
    ],
    kpis: { self_consumption: 77, co2_reduction_tonnes_yr: 205, flexibility_mw: 3.4 },
  },
]

export const siteWithoutKpis: DemoSite = {
  id: 5,
  name: 'Leuven Campus Pilot',
  country: 'BE',
  city: 'Leuven',
  latitude: 50.88,
  longitude: 4.7,
  site_type: 'Campus',
  description: 'Commissioning in Q4 2026 — monitoring data not yet available.',
  assets: null,
  kpis: null,
}

export const siteConfigs = [
  {
    id: 1,
    name: 'Amsterdam-Noord LEC',
    description: '14 buildings on a shared 630 kW MV connection.',
    project_type: 'DISTRICT',
    latitude: 52.40012,
    longitude: 4.92034,
    buildings: [
      { name: 'Residential block A', floor_area_m2: 6400, count: 6 },
      { name: 'Office', floor_area_m2: 3200, count: 2 },
    ],
    assets: [
      { type: 'SOLAR_PV', capacity_kw: 450, count: 14 },
      { type: 'BATTERY', capacity_kw: 500, count: 1 },
      { type: 'HEAT_PUMP', capacity_kw: 320, count: 14 },
    ],
  },
  {
    id: 3,
    name: 'Uppsala Solby',
    description: 'Housing cooperative with seasonal storage.',
    project_type: 'SINGLE_BUILDING',
    latitude: 59.85861,
    longitude: 17.63889,
    buildings: [{ type: 'apartment_block', floor_area_m2: 12800, count: 1 }],
    assets: [
      { type: 'HEAT_PUMP', capacity_kw: 640, count: 32 },
      { type: 'SOLAR_PV', capacity_kw: 280 },
    ],
  },
  {
    id: 4,
    name: 'Gent Energiehaven',
    description: null,
    project_type: 'ENERGY_HUB',
    latitude: 51.05,
    longitude: 3.72,
    assets: [
      { type: 'BATTERY', capacity_kw: 2000, count: 2 },
      { type: 'EV_CHARGER', capacity_kw: 350, count: 4 },
      { type: 'SOLAR_PV', capacity_kw: 1250 },
    ],
  },
]
