import type {
  P2PAuctionRequest,
  TariffFairnessRequest,
  TariffType,
} from '@/lib/api/community-markets'

export interface P2PPreset {
  id: string
  name: string
  badgeLabel: 'Sample scenario (labelled)'
  region: string
  description: string
  payload: P2PAuctionRequest
}

export interface TariffFairnessPreset {
  id: string
  name: string
  badgeLabel: 'Sample scenario (labelled)'
  region: string
  description: string
  payload: TariffFairnessRequest
}

export const TARIFF_LABELS: Record<TariffType, string> = {
  volumetric_net: 'Volumetric (Net)',
  volumetric_gross: 'Volumetric (Gross)',
  non_coincident_capacity: 'Non-Coincident Capacity',
  coincident_peak_capacity: 'Coincident-Peak Capacity',
  two_part: 'Two-Part (Fixed + Var)',
  ramsey: 'Ramsey-Boiteux',
}

export const MECHANISM_LABELS: Record<string, string> = {
  uniform: 'Uniform Clearing',
  pay_as_bid: 'Pay-as-Bid (Bilateral-k)',
  mcafee: 'McAfee (DSIC)',
  ptdf_lmp: 'PTDF Locational (LMP)',
}

// 24-hour solar curve factor (00:00–23:00, clear-sky summer NL/BE)
const SOLAR_24H = [
  0.0, 0.0, 0.0, 0.0, 0.0, 0.04, 0.16, 0.34, 0.56, 0.76, 0.9, 0.98, 1.0, 0.96, 0.86,
  0.7, 0.5, 0.28, 0.1, 0.02, 0.0, 0.0, 0.0, 0.0,
]

// 24-hour residential evening-peaking load shape (kW or kWh/h)
const RESIDENTIAL_24H = [
  0.42, 0.38, 0.36, 0.36, 0.4, 0.55, 0.82, 1.15, 1.05, 0.85, 0.78, 0.82, 0.9, 0.84,
  0.8, 0.92, 1.25, 1.85, 2.2, 2.05, 1.75, 1.35, 0.9, 0.58,
]

// 24-hour daytime office + workplace EV charging load shape
const OFFICE_EV_24H = [
  0.5, 0.48, 0.46, 0.46, 0.5, 0.65, 1.1, 2.2, 3.6, 4.4, 4.6, 4.3, 3.8, 4.1, 4.2,
  3.7, 2.8, 1.6, 0.95, 0.72, 0.62, 0.58, 0.54, 0.52,
]

// 24-hour school daytime load shape
const SCHOOL_24H = [
  0.35, 0.32, 0.32, 0.32, 0.35, 0.45, 0.7, 1.4, 2.5, 2.9, 3.0, 2.8, 2.6, 2.7, 2.4,
  1.8, 1.0, 0.65, 0.5, 0.44, 0.4, 0.38, 0.36, 0.35,
]

function scaleSeries(base: number[], factor: number): number[] {
  return base.map((v) => Number((v * factor).toFixed(3)))
}

export const P2P_PRESETS: P2PPreset[] = [
  {
    id: 'nl_lec_6_participants',
    name: 'Dutch 6-Participant LEC (Summer PV + EV)',
    badgeLabel: 'Sample scenario (labelled)',
    region: 'NL · 24h Hourly (kWh/h)',
    description:
      'Six-building Dutch energy community (3 solar prosumers, 2 apartment blocks, 1 daytime office EV hub) clearing at EUR 0.32/kWh retail vs EUR 0.08/kWh feed-in tariff.',
    payload: {
      agents: [
        {
          agent_id: 'solar_terrace_a',
          label: 'Solar Terrace A (PV 8 kWp)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 0.85),
          generation_kwh: scaleSeries(SOLAR_24H, 6.2),
        },
        {
          agent_id: 'solar_terrace_b',
          label: 'Solar Terrace B (PV 9 kWp)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 0.95),
          generation_kwh: scaleSeries(SOLAR_24H, 7.0),
        },
        {
          agent_id: 'school_rooftop',
          label: 'Primary School (PV 14 kWp)',
          load_kwh: scaleSeries(SCHOOL_24H, 1.0),
          generation_kwh: scaleSeries(SOLAR_24H, 10.5),
        },
        {
          agent_id: 'office_ev_hub',
          label: 'Neighborhood Office & EV Hub',
          load_kwh: scaleSeries(OFFICE_EV_24H, 1.15),
          generation_kwh: scaleSeries(SOLAR_24H, 1.2),
        },
        {
          agent_id: 'apartment_north',
          label: 'North Apartments (No PV)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 1.5),
          generation_kwh: scaleSeries(SOLAR_24H, 0.0),
        },
        {
          agent_id: 'apartment_south',
          label: 'South Apartments (No PV)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 1.35),
          generation_kwh: scaleSeries(SOLAR_24H, 0.0),
        },
      ],
      retail_price_eur_per_kwh: 0.32,
      feed_in_tariff_eur_per_kwh: 0.08,
      mechanism: 'uniform',
      k_factor: 0.5,
      tie_breaking: 'pro_rata',
      settlement_rule: 'bilateral_k',
      dt_hours: 1.0,
      include_period_results: true,
      compare_all_mechanisms: true,
    },
  },
  {
    id: 'nl_post_net_metering_2027',
    name: 'Post Net-Metering Spread (NL 2027 Phase-Out)',
    badgeLabel: 'Sample scenario (labelled)',
    region: 'NL · 24h High Spread',
    description:
      'Illustrates post-salderingsregeling retail/export spread (EUR 0.38/kWh retail vs EUR 0.05/kWh export) with heterogeneous bid/ask shading across six community members.',
    payload: {
      agents: [
        {
          agent_id: 'prosumer_villa_1',
          label: 'Prosumer Villa 1 (PV 10 kWp)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 1.0),
          generation_kwh: scaleSeries(SOLAR_24H, 8.0),
          ask_price_eur_per_kwh: 0.11,
        },
        {
          agent_id: 'prosumer_villa_2',
          label: 'Prosumer Villa 2 (PV 8 kWp)',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 0.9),
          generation_kwh: scaleSeries(SOLAR_24H, 6.4),
          ask_price_eur_per_kwh: 0.13,
        },
        {
          agent_id: 'community_hall_pv',
          label: 'Community Hall (PV 15 kWp)',
          load_kwh: scaleSeries(SCHOOL_24H, 0.85),
          generation_kwh: scaleSeries(SOLAR_24H, 11.2),
          ask_price_eur_per_kwh: 0.09,
        },
        {
          agent_id: 'ev_fleet_depot',
          label: 'Shared EV Depot',
          load_kwh: scaleSeries(OFFICE_EV_24H, 1.35),
          generation_kwh: scaleSeries(SOLAR_24H, 0.0),
          bid_price_eur_per_kwh: 0.31,
        },
        {
          agent_id: 'social_housing_a',
          label: 'Social Housing Block A',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 1.65),
          generation_kwh: scaleSeries(SOLAR_24H, 0.0),
          bid_price_eur_per_kwh: 0.34,
        },
        {
          agent_id: 'social_housing_b',
          label: 'Social Housing Block B',
          load_kwh: scaleSeries(RESIDENTIAL_24H, 1.4),
          generation_kwh: scaleSeries(SOLAR_24H, 0.0),
          bid_price_eur_per_kwh: 0.29,
        },
      ],
      retail_price_eur_per_kwh: 0.38,
      feed_in_tariff_eur_per_kwh: 0.05,
      mechanism: 'mcafee',
      k_factor: 0.5,
      tie_breaking: 'pro_rata',
      settlement_rule: 'bilateral_k',
      dt_hours: 1.0,
      include_period_results: true,
      compare_all_mechanisms: true,
    },
  },
]

export const TARIFF_PRESETS: TariffFairnessPreset[] = [
  {
    id: 'nl_be_6_prosumer_feeder',
    name: 'NL / BE 6-Customer LV Feeder (Prosumer Equity)',
    badgeLabel: 'Sample scenario (labelled)',
    region: 'NL / BE · 24h Hourly (kW)',
    description:
      'Compares all 6 revenue-adequate network tariff designs plus exact Shapley, least-core, and nucleolus cost allocations across 3 higher-income PV prosumers and 3 lower-income non-prosumers.',
    payload: {
      customers: [
        {
          customer_id: 'prosumer_detached_1',
          label: 'Detached Home 1 (PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.35),
          pv_generation_kw: scaleSeries(SOLAR_24H, 6.0),
          is_prosumer: true,
          price_elasticity: 0.32,
          annual_income_eur: 78000,
        },
        {
          customer_id: 'prosumer_detached_2',
          label: 'Detached Home 2 (PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.25),
          pv_generation_kw: scaleSeries(SOLAR_24H, 5.4),
          is_prosumer: true,
          price_elasticity: 0.28,
          annual_income_eur: 71000,
        },
        {
          customer_id: 'prosumer_townhouse_3',
          label: 'Townhouse 3 (PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.05),
          pv_generation_kw: scaleSeries(SOLAR_24H, 4.4),
          is_prosumer: true,
          price_elasticity: 0.25,
          annual_income_eur: 62000,
        },
        {
          customer_id: 'tenant_flat_1',
          label: 'Tenant Flat 1 (No PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 0.95),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.14,
          annual_income_eur: 31000,
        },
        {
          customer_id: 'tenant_flat_2',
          label: 'Tenant Flat 2 (No PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 0.85),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.12,
          annual_income_eur: 27500,
        },
        {
          customer_id: 'row_house_3',
          label: 'Row House 3 (No PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.15),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.18,
          annual_income_eur: 42000,
        },
      ],
      dso_revenue_requirement_eur: 1200,
      dt_hours: 1.0,
      benchmark_tariff: 'coincident_peak_capacity',
      coincident_peak_top_k: 2,
      two_part_fixed_share: 0.4,
      two_part_residual_basis: 'volumetric_net',
      ramsey_mode: 'harberger',
      ramsey_volume_basis: 'volumetric_net',
      include_cooperative_allocation: true,
      cooperative_params: {
        compute_nucleolus: true,
      },
    },
  },
  {
    id: 'se_nordic_power_tariff_feeder',
    name: 'Nordic Evening-Peak Capacity Feeder (6 Customers)',
    badgeLabel: 'Sample scenario (labelled)',
    region: 'SE · 24h Evening Peak (kW)',
    description:
      'Evaluates coincident-peak power tariffs vs volumetric & two-part structures under high heat-pump/EV evening coincidence with EUR 1,800 DSO revenue recovery.',
    payload: {
      customers: [
        {
          customer_id: 'hp_pv_villa_1',
          label: 'HP + PV Villa 1',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.9),
          pv_generation_kw: scaleSeries(SOLAR_24H, 4.5),
          is_prosumer: true,
          price_elasticity: 0.3,
          annual_income_eur: 82000,
        },
        {
          customer_id: 'hp_pv_villa_2',
          label: 'HP + PV Villa 2',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.75),
          pv_generation_kw: scaleSeries(SOLAR_24H, 4.0),
          is_prosumer: true,
          price_elasticity: 0.26,
          annual_income_eur: 74000,
        },
        {
          customer_id: 'daytime_workshop',
          label: 'Daytime Workshop (PV)',
          load_kw: scaleSeries(OFFICE_EV_24H, 1.05),
          pv_generation_kw: scaleSeries(SOLAR_24H, 5.2),
          is_prosumer: true,
          price_elasticity: 0.35,
          annual_income_eur: 90000,
        },
        {
          customer_id: 'apartment_dh_1',
          label: 'District-Heated Flat 1',
          load_kw: scaleSeries(RESIDENTIAL_24H, 0.75),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.14,
          annual_income_eur: 35000,
        },
        {
          customer_id: 'apartment_dh_2',
          label: 'District-Heated Flat 2',
          load_kw: scaleSeries(RESIDENTIAL_24H, 0.8),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.15,
          annual_income_eur: 38000,
        },
        {
          customer_id: 'electric_home_no_pv',
          label: 'All-Electric Home (No PV)',
          load_kw: scaleSeries(RESIDENTIAL_24H, 1.55),
          pv_generation_kw: scaleSeries(SOLAR_24H, 0.0),
          is_prosumer: false,
          price_elasticity: 0.2,
          annual_income_eur: 48000,
        },
      ],
      dso_revenue_requirement_eur: 1800,
      dt_hours: 1.0,
      benchmark_tariff: 'coincident_peak_capacity',
      coincident_peak_top_k: 3,
      two_part_fixed_share: 0.35,
      two_part_residual_basis: 'coincident_peak_capacity',
      ramsey_mode: 'harberger',
      ramsey_volume_basis: 'volumetric_net',
      include_cooperative_allocation: true,
      cooperative_params: {
        compute_nucleolus: true,
      },
    },
  },
]
