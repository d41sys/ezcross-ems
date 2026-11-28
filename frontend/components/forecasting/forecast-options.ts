import type { ForecastType, WeatherModel } from '@/lib/api/forecast-tasks'

/** Forecast carriers with the copy shown in the type picker. */
export const FORECAST_TYPE_OPTIONS: { id: ForecastType; label: string; description: string }[] = [
  { id: 'electric_demand', label: 'Electric demand', description: 'Facility and building power load (kW / kWh)' },
  { id: 'pv_generation', label: 'PV generation', description: 'Solar photovoltaic power yield' },
  { id: 'market_price', label: 'Market price', description: 'Day-ahead tariff or wholesale price' },
  { id: 'heat_demand', label: 'Heat demand', description: 'Space heating or district cooling load' },
]

export const FORECAST_TYPE_LABELS: Record<ForecastType, string> = {
  electric_demand: 'Electric demand',
  pv_generation: 'PV generation',
  market_price: 'Market price',
  heat_demand: 'Heat demand',
}

/** Unit of the forecast target per forecast type. */
export const FORECAST_UNITS: Record<ForecastType, string> = {
  electric_demand: 'kW',
  pv_generation: 'kW',
  market_price: 'EUR/MWh',
  heat_demand: 'kW',
}

/** Recommended covariate feature pack per forecast type. */
export const DEFAULT_FEATURE_PACKS: Record<ForecastType, string[]> = {
  electric_demand: ['temperature', 'humidity', 'hour', 'weekday', 'holiday', 'target_lag_24h', 'rolling_mean_24h'],
  pv_generation: ['irradiance', 'cloud_cover', 'temperature', 'solar_elevation', 'hour', 'target_lag_24h'],
  market_price: ['hour', 'weekday', 'holiday', 'demand_forecast', 'renewable_forecast', 'target_lag_24h'],
  heat_demand: ['temperature', 'humidity', 'wind_speed', 'hour', 'weekday', 'target_lag_24h', 'rolling_mean_24h'],
}

export type FeatureSource = 'weather' | 'calendar' | 'lag' | 'market'

export const FEATURE_SOURCES: { id: FeatureSource; label: string }[] = [
  { id: 'weather', label: 'Weather forecast' },
  { id: 'calendar', label: 'Seasonal & calendar' },
  { id: 'lag', label: 'Target history' },
  { id: 'market', label: 'Grid & market forecasts' },
]

/**
 * Every covariate the workbench can request, grouped by where it comes from. Weather features come from
 * the forecast-data crawl; seasonal & calendar ones are computed from the timestamp (and site).
 */
export const FEATURE_CATALOG: { id: string; source: FeatureSource; description: string }[] = [
  { id: 'temperature', source: 'weather', description: 'Outdoor air temperature at 2 m (°C)' },
  { id: 'humidity', source: 'weather', description: 'Relative humidity at 2 m (%)' },
  { id: 'wind_speed', source: 'weather', description: 'Wind speed at 10 m (km/h)' },
  { id: 'cloud_cover', source: 'weather', description: 'Total cloud cover (%)' },
  { id: 'irradiance', source: 'weather', description: 'Global horizontal irradiance (W/m²)' },
  { id: 'direct_irradiance', source: 'weather', description: 'Direct irradiance (W/m²)' },
  { id: 'diffuse_irradiance', source: 'weather', description: 'Diffuse irradiance (W/m²)' },
  { id: 'hour', source: 'calendar', description: 'Hour of day (0–23)' },
  { id: 'weekday', source: 'calendar', description: 'Day of week' },
  { id: 'holiday', source: 'calendar', description: 'Dutch public holiday flag' },
  { id: 'solar_elevation', source: 'calendar', description: 'Sun elevation angle (°), from time and site' },
  { id: 'target_lag_24h', source: 'lag', description: 'Target value 24 h earlier' },
  { id: 'rolling_mean_24h', source: 'lag', description: 'Mean of the last 24 h' },
  { id: 'demand_forecast', source: 'market', description: 'System demand forecast' },
  { id: 'renewable_forecast', source: 'market', description: 'Wind + solar generation forecast' },
]

/** Seasonal & calendar features: offered once the user opts in to computing them. */
export const SEASONAL_FEATURES = new Set(FEATURE_CATALOG.filter((f) => f.source === 'calendar').map((f) => f.id))
/** Weather features: offered once the forecast-data crawl has returned them. */
export const WEATHER_FEATURES = new Set(FEATURE_CATALOG.filter((f) => f.source === 'weather').map((f) => f.id))

/** `in_file`: covariates are columns of the historical dataset itself (no crawl); `open_meteo`: crawled weather. */
export const IN_FILE_PROVIDER = 'in_file'
export const COVARIATE_PROVIDERS: { id: string; label: string }[] = [
  { id: IN_FILE_PROVIDER, label: 'In file' },
  { id: 'open_meteo', label: 'Open-Meteo' },
]

/** Numerical weather models Open-Meteo serves for the Netherlands and Europe. */
export const WEATHER_MODELS: { id: WeatherModel; label: string; description: string }[] = [
  { id: 'knmi_seamless', label: 'KNMI Harmonie', description: 'Dutch 2 km model, best for NL sites (2.5 days, then ECMWF)' },
  { id: 'icon_seamless', label: 'DWD ICON', description: 'German ICON-D2 / EU / global blend (up to 7.5 days)' },
  { id: 'ecmwf_ifs025', label: 'ECMWF IFS', description: 'European 0.25° global model (up to 15 days)' },
]

export const CADENCE_OPTIONS: { days: number; label: string }[] = [
  { days: 1, label: 'Every day' },
  { days: 2, label: 'Every 2 days' },
  { days: 7, label: 'Every 7 days (weekly)' },
  { days: 14, label: 'Every 14 days' },
  { days: 30, label: 'Every 30 days (monthly)' },
]

const MODEL_LABELS: Record<string, string> = {
  auto: 'Auto selection',
  seasonal_naive: 'Seasonal naive',
  ets: 'Holt-Winters (ETS)',
  quantile_gbm: 'LightGBM quantile',
  tide: 'TiDE',
  lstm: 'LSTM',
  gru: 'GRU',
  xgboost: 'XGBoost',
}

/** Human label for a model id when the catalog is not at hand (task lists); unknown ids are upper-cased. */
export function modelLabel(modelId: string): string {
  return MODEL_LABELS[modelId] ?? modelId.toUpperCase()
}

