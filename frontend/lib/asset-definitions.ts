/**
 * Declarative asset definition registry and pure validation helpers.
 *
 * Every asset type is described once as data (fields, units, limits, defaults,
 * and cross-field physics rules). Inspector forms render directly from these
 * definitions, so adding a new asset type requires no new form code.
 */

export type AssetCarrier = 'electricity' | 'heat' | 'cooling' | 'mobility' | 'gas' | 'multi-energy'

export type AssetFieldKind = 'number' | 'select' | 'boolean'

export type AssetFieldValue = number | string | boolean

export interface AssetFieldOption {
  readonly value: string
  readonly label: string
}

interface AssetFieldBase {
  readonly key: string
  readonly label: string
  readonly required?: boolean
  readonly hint?: string
  readonly section?: string
}

export interface AssetNumberFieldDefinition extends AssetFieldBase {
  readonly kind: 'number'
  readonly unit?: string
  readonly min?: number
  readonly max?: number
  readonly step?: number
  readonly integer?: boolean
  readonly defaultValue: number
}

export interface AssetSelectFieldDefinition extends AssetFieldBase {
  readonly kind: 'select'
  readonly options: readonly AssetFieldOption[]
  readonly defaultValue: string
}

export interface AssetBooleanFieldDefinition extends AssetFieldBase {
  readonly kind: 'boolean'
  readonly defaultValue: boolean
}

export type AssetFieldDefinition =
  | AssetNumberFieldDefinition
  | AssetSelectFieldDefinition
  | AssetBooleanFieldDefinition

export interface AssetCrossFieldRule {
  readonly id: string
  /** Field keys highlighted when this rule fails. */
  readonly fields?: readonly string[]
  /** Returns a clear human-readable message when violated, or null when valid. */
  readonly validate: (
    values: Readonly<Record<string, AssetFieldValue>>,
    definition: AssetTypeDefinition,
  ) => string | null
}

export interface AssetTypeDefinition {
  readonly type: string
  readonly aliases?: readonly string[]
  readonly label: string
  readonly shortLabel: string
  readonly carrier: AssetCarrier
  readonly description: string
  readonly fields: readonly AssetFieldDefinition[]
  readonly crossFieldRules?: readonly AssetCrossFieldRule[]
  readonly defaultCapacityKw?: number
  readonly defaultStorageKwh?: number | null
  readonly defaultEfficiency?: number | null
  /** Whether the backend `POST /assets` endpoint accepts creating this type (default: true). */
  readonly creatable?: boolean
}

export interface AssetValidationResult {
  readonly valid: boolean
  readonly values: Record<string, AssetFieldValue>
  readonly fieldErrors: Record<string, string>
  readonly formErrors: string[]
  /** All field keys implicated by either a field error or a failed cross-field rule. */
  readonly invalidFields: ReadonlySet<string>
}

// ── Formatting helpers ────────────────────────────────────────────────────────

const NUMBER_FORMATTER = new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 })

function formatLimitNumber(value: number): string {
  return NUMBER_FORMATTER.format(value)
}

function withUnit(value: number, unit?: string): string {
  return unit ? `${value} ${unit}` : String(value)
}

/**
 * Formats a numeric field's min/max bounds for display in the inspector,
 * e.g. `"0–90 °"`, `"1–100,000 kWh"`, `"≥ 0 kW"`.
 */
export function formatFieldLimit(field: AssetFieldDefinition): string | null {
  if (field.kind !== 'number') return null
  const suffix = field.unit ? ` ${field.unit}` : ''
  if (field.min !== undefined && field.max !== undefined) {
    return `${formatLimitNumber(field.min)}–${formatLimitNumber(field.max)}${suffix}`
  }
  if (field.min !== undefined) {
    return `≥ ${formatLimitNumber(field.min)}${suffix}`
  }
  if (field.max !== undefined) {
    return `≤ ${formatLimitNumber(field.max)}${suffix}`
  }
  return null
}

// ── Built-in DigiRES asset definitions ────────────────────────────────────────

export const SOLAR_PV_DEFINITION: AssetTypeDefinition = {
  type: 'SOLAR_PV',
  label: 'Solar PV',
  shortLabel: 'PV',
  carrier: 'electricity',
  description: 'Photovoltaic array with inverter conversion and optional curtailment.',
  defaultCapacityKw: 10,
  defaultEfficiency: 0.96,
  fields: [
    {
      key: 'capacity_kw',
      label: 'Peak capacity',
      kind: 'number',
      unit: 'kWp',
      min: 0.1,
      max: 100000,
      step: 0.5,
      required: true,
      defaultValue: 10,
      section: 'Sizing',
    },
    {
      key: 'tilt_deg',
      label: 'Tilt angle',
      kind: 'number',
      unit: '°',
      min: 0,
      max: 90,
      step: 1,
      required: true,
      defaultValue: 35,
      section: 'Orientation',
    },
    {
      key: 'azimuth_deg',
      label: 'Azimuth',
      kind: 'number',
      unit: '°',
      min: 0,
      max: 360,
      step: 1,
      required: true,
      defaultValue: 180,
      hint: '0° north, 180° south',
      section: 'Orientation',
    },
    {
      key: 'inverter_efficiency_pct',
      label: 'Inverter efficiency',
      kind: 'number',
      unit: '%',
      min: 50,
      max: 100,
      step: 0.5,
      required: true,
      defaultValue: 96,
      section: 'Performance',
    },
    {
      key: 'curtailment_allowed',
      label: 'Curtailment allowed',
      kind: 'boolean',
      defaultValue: true,
      hint: 'Allow reducing output during export limits or negative prices',
      section: 'Control',
    },
  ],
}

export const BATTERY_DEFINITION: AssetTypeDefinition = {
  type: 'BATTERY',
  aliases: ['BESS'],
  label: 'Battery (BESS)',
  shortLabel: 'BESS',
  carrier: 'electricity',
  description: 'Stationary battery energy storage system with State of Charge (SoC) bounds.',
  defaultCapacityKw: 20,
  defaultStorageKwh: 40,
  defaultEfficiency: 0.9,
  fields: [
    {
      key: 'storage_kwh',
      label: 'Storage capacity',
      kind: 'number',
      unit: 'kWh',
      min: 1,
      max: 100000,
      step: 1,
      required: true,
      defaultValue: 40,
      section: 'Sizing',
    },
    {
      key: 'max_power_kw',
      label: 'Max charge/discharge power',
      kind: 'number',
      unit: 'kW',
      min: 0.5,
      max: 50000,
      step: 0.5,
      required: true,
      defaultValue: 20,
      section: 'Sizing',
    },
    {
      key: 'min_soc_pct',
      label: 'Minimum SoC',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 90,
      step: 1,
      required: true,
      defaultValue: 10,
      section: 'State of Charge',
    },
    {
      key: 'max_soc_pct',
      label: 'Maximum SoC',
      kind: 'number',
      unit: '%',
      min: 10,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 95,
      section: 'State of Charge',
    },
    {
      key: 'initial_soc_pct',
      label: 'Initial SoC',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 50,
      section: 'State of Charge',
    },
    {
      key: 'round_trip_efficiency_pct',
      label: 'Round-trip efficiency',
      kind: 'number',
      unit: '%',
      min: 50,
      max: 100,
      step: 0.5,
      required: true,
      defaultValue: 90,
      section: 'Performance',
    },
  ],
  crossFieldRules: [
    {
      id: 'min_soc_lte_max_soc',
      fields: ['min_soc_pct', 'max_soc_pct'],
      validate: (values) => {
        const minSoc = Number(values.min_soc_pct)
        const maxSoc = Number(values.max_soc_pct)
        if (minSoc > maxSoc) {
          return `Minimum SoC (${minSoc} %) cannot exceed Maximum SoC (${maxSoc} %)`
        }
        return null
      },
    },
    {
      id: 'initial_soc_within_bounds',
      fields: ['min_soc_pct', 'max_soc_pct', 'initial_soc_pct'],
      validate: (values) => {
        const minSoc = Number(values.min_soc_pct)
        const maxSoc = Number(values.max_soc_pct)
        const initialSoc = Number(values.initial_soc_pct)
        if (minSoc <= maxSoc && (initialSoc < minSoc || initialSoc > maxSoc)) {
          return `Initial SoC (${initialSoc} %) must be between Minimum SoC (${minSoc} %) and Maximum SoC (${maxSoc} %)`
        }
        return null
      },
    },
  ],
}

export const EV_CHARGER_DEFINITION: AssetTypeDefinition = {
  type: 'EV_CHARGER',
  label: 'EV charger',
  shortLabel: 'EV',
  carrier: 'mobility',
  description: 'Managed electric vehicle charging point with optional V2G bidirectionality.',
  defaultCapacityKw: 11,
  defaultEfficiency: 0.92,
  fields: [
    {
      key: 'max_power_kw',
      label: 'Max power',
      kind: 'number',
      unit: 'kW',
      min: 1.4,
      max: 350,
      step: 0.1,
      required: true,
      defaultValue: 11,
      section: 'Sizing',
    },
    {
      key: 'min_power_kw',
      label: 'Min power',
      kind: 'number',
      unit: 'kW',
      min: 0,
      max: 350,
      step: 0.1,
      required: true,
      defaultValue: 1.4,
      section: 'Sizing',
    },
    {
      key: 'charger_count',
      label: 'Charger count',
      kind: 'number',
      unit: 'units',
      min: 1,
      max: 500,
      step: 1,
      integer: true,
      required: true,
      defaultValue: 1,
      section: 'Sizing',
    },
    {
      key: 'charging_efficiency_pct',
      label: 'Charging efficiency',
      kind: 'number',
      unit: '%',
      min: 70,
      max: 100,
      step: 0.5,
      required: true,
      defaultValue: 92,
      section: 'Performance',
    },
    {
      key: 'v2g_enabled',
      label: 'Bidirectional V2G',
      kind: 'boolean',
      defaultValue: false,
      hint: 'Allow vehicle-to-grid discharge for upward flexibility',
      section: 'Control',
    },
  ],
  crossFieldRules: [
    {
      id: 'min_power_lte_max_power',
      fields: ['min_power_kw', 'max_power_kw'],
      validate: (values) => {
        const minPower = Number(values.min_power_kw)
        const maxPower = Number(values.max_power_kw)
        if (minPower > maxPower) {
          return `Min power (${minPower} kW) cannot exceed Max power (${maxPower} kW)`
        }
        return null
      },
    },
  ],
}

export const HEAT_PUMP_DEFINITION: AssetTypeDefinition = {
  type: 'HEAT_PUMP',
  label: 'Heat pump',
  shortLabel: 'HP',
  carrier: 'heat',
  description: 'Electric-to-thermal heat pump coupling electricity and heating carriers.',
  defaultCapacityKw: 12,
  defaultEfficiency: 0.35,
  fields: [
    {
      key: 'thermal_capacity_kw',
      label: 'Thermal capacity',
      kind: 'number',
      unit: 'kW',
      min: 1,
      max: 5000,
      step: 0.5,
      required: true,
      defaultValue: 12,
      section: 'Sizing',
    },
    {
      key: 'nominal_cop',
      label: 'Nominal COP',
      kind: 'number',
      unit: 'COP',
      min: 1.5,
      max: 7,
      step: 0.1,
      required: true,
      defaultValue: 3.5,
      hint: 'Coefficient of performance at nominal operating conditions',
      section: 'Performance',
    },
    {
      key: 'min_modulation_pct',
      label: 'Minimum modulation',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 25,
      hint: 'Lowest stable load within the asset modulation range',
      section: 'Control',
    },
    {
      key: 'flow_temperature_c',
      label: 'Flow temperature',
      kind: 'number',
      unit: '°C',
      min: 25,
      max: 75,
      step: 1,
      required: true,
      defaultValue: 45,
      section: 'Thermal',
    },
  ],
}

export const THERMAL_STORAGE_DEFINITION: AssetTypeDefinition = {
  type: 'THERMAL_STORAGE',
  label: 'Thermal storage',
  shortLabel: 'TES',
  carrier: 'heat',
  description: 'Sensible thermal energy storage buffer tank with standing heat losses.',
  defaultCapacityKw: 25,
  defaultStorageKwh: 100,
  creatable: false,
  fields: [
    {
      key: 'storage_kwh',
      label: 'Storage capacity',
      kind: 'number',
      unit: 'kWh',
      min: 1,
      max: 100000,
      step: 1,
      required: true,
      defaultValue: 100,
      section: 'Sizing',
    },
    {
      key: 'max_thermal_power_kw',
      label: 'Max thermal power',
      kind: 'number',
      unit: 'kW',
      min: 0.5,
      max: 20000,
      step: 0.5,
      required: true,
      defaultValue: 25,
      section: 'Sizing',
    },
    {
      key: 'standing_loss_pct_h',
      label: 'Standing loss',
      kind: 'number',
      unit: '%/h',
      min: 0,
      max: 5,
      step: 0.05,
      required: true,
      defaultValue: 0.2,
      section: 'Performance',
    },
    {
      key: 'min_temperature_c',
      label: 'Minimum temperature',
      kind: 'number',
      unit: '°C',
      min: 5,
      max: 90,
      step: 1,
      required: true,
      defaultValue: 35,
      section: 'Thermal',
    },
    {
      key: 'max_temperature_c',
      label: 'Maximum temperature',
      kind: 'number',
      unit: '°C',
      min: 10,
      max: 99,
      step: 1,
      required: true,
      defaultValue: 80,
      section: 'Thermal',
    },
  ],
  crossFieldRules: [
    {
      id: 'min_temp_lt_max_temp',
      fields: ['min_temperature_c', 'max_temperature_c'],
      validate: (values) => {
        const minTemp = Number(values.min_temperature_c)
        const maxTemp = Number(values.max_temperature_c)
        if (minTemp >= maxTemp) {
          return `Minimum temperature (${minTemp} °C) must be less than Maximum temperature (${maxTemp} °C)`
        }
        return null
      },
    },
  ],
}

export const BOILER_DEFINITION: AssetTypeDefinition = {
  type: 'BOILER',
  label: 'Boiler',
  shortLabel: 'Boiler',
  carrier: 'heat',
  description: 'Combustion or electric peak boiler serving building heating demand.',
  defaultCapacityKw: 24,
  defaultEfficiency: 0.92,
  fields: [
    {
      key: 'thermal_capacity_kw',
      label: 'Thermal capacity',
      kind: 'number',
      unit: 'kW',
      min: 1,
      max: 10000,
      step: 1,
      required: true,
      defaultValue: 24,
      section: 'Sizing',
    },
    {
      key: 'thermal_efficiency_pct',
      label: 'Thermal efficiency',
      kind: 'number',
      unit: '%',
      min: 50,
      max: 100,
      step: 0.5,
      required: true,
      defaultValue: 92,
      section: 'Performance',
    },
    {
      key: 'min_load_ratio_pct',
      label: 'Minimum load ratio',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 20,
      section: 'Control',
    },
  ],
}

export const CHP_DEFINITION: AssetTypeDefinition = {
  type: 'CHP',
  label: 'CHP',
  shortLabel: 'CHP',
  carrier: 'multi-energy',
  description: 'Combined heat and power unit co-generating electricity and thermal output.',
  defaultCapacityKw: 50,
  defaultEfficiency: 0.85,
  fields: [
    {
      key: 'electric_capacity_kw',
      label: 'Electric capacity',
      kind: 'number',
      unit: 'kW',
      min: 1,
      max: 50000,
      step: 1,
      required: true,
      defaultValue: 50,
      section: 'Sizing',
    },
    {
      key: 'thermal_capacity_kw',
      label: 'Thermal capacity',
      kind: 'number',
      unit: 'kW',
      min: 1,
      max: 100000,
      step: 1,
      required: true,
      defaultValue: 80,
      section: 'Sizing',
    },
    {
      key: 'electric_efficiency_pct',
      label: 'Electric efficiency',
      kind: 'number',
      unit: '%',
      min: 10,
      max: 65,
      step: 0.5,
      required: true,
      defaultValue: 35,
      section: 'Performance',
    },
    {
      key: 'thermal_efficiency_pct',
      label: 'Thermal efficiency',
      kind: 'number',
      unit: '%',
      min: 15,
      max: 85,
      step: 0.5,
      required: true,
      defaultValue: 50,
      section: 'Performance',
    },
    {
      key: 'min_modulation_pct',
      label: 'Minimum modulation',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 40,
      section: 'Control',
    },
  ],
  crossFieldRules: [
    {
      id: 'total_efficiency_lte_100',
      fields: ['electric_efficiency_pct', 'thermal_efficiency_pct'],
      validate: (values) => {
        const electric = Number(values.electric_efficiency_pct)
        const thermal = Number(values.thermal_efficiency_pct)
        if (electric + thermal > 100) {
          return `Combined electric (${electric} %) and thermal (${thermal} %) efficiency cannot exceed 100 %`
        }
        return null
      },
    },
  ],
}

export const SOLAR_THERMAL_DEFINITION: AssetTypeDefinition = {
  type: 'SOLAR_THERMAL',
  label: 'Solar thermal',
  shortLabel: 'ST',
  carrier: 'heat',
  description: 'Solar thermal collector array harvesting irradiance for heating and domestic hot water.',
  defaultCapacityKw: 15,
  defaultEfficiency: 0.75,
  fields: [
    {
      key: 'thermal_capacity_kw',
      label: 'Thermal capacity',
      kind: 'number',
      unit: 'kW',
      min: 0.5,
      max: 50000,
      step: 0.5,
      required: true,
      defaultValue: 15,
      section: 'Sizing',
    },
    {
      key: 'collector_area_m2',
      label: 'Collector area',
      kind: 'number',
      unit: 'm²',
      min: 1,
      max: 100000,
      step: 0.5,
      required: true,
      defaultValue: 20,
      section: 'Sizing',
    },
    {
      key: 'tilt_deg',
      label: 'Collector tilt',
      kind: 'number',
      unit: '°',
      min: 0,
      max: 90,
      step: 1,
      required: true,
      defaultValue: 35,
      section: 'Orientation',
    },
    {
      key: 'azimuth_deg',
      label: 'Azimuth',
      kind: 'number',
      unit: '°',
      min: 0,
      max: 360,
      step: 1,
      required: true,
      defaultValue: 180,
      hint: '0° north, 180° south',
      section: 'Orientation',
    },
    {
      key: 'optical_efficiency_pct',
      label: 'Optical efficiency',
      kind: 'number',
      unit: '%',
      min: 30,
      max: 95,
      step: 0.5,
      required: true,
      defaultValue: 75,
      section: 'Performance',
    },
    {
      key: 'min_flow_temperature_c',
      label: 'Minimum flow temperature',
      kind: 'number',
      unit: '°C',
      min: 20,
      max: 90,
      step: 1,
      required: true,
      defaultValue: 40,
      section: 'Thermal',
    },
    {
      key: 'max_flow_temperature_c',
      label: 'Maximum flow temperature',
      kind: 'number',
      unit: '°C',
      min: 30,
      max: 120,
      step: 1,
      required: true,
      defaultValue: 85,
      section: 'Thermal',
    },
  ],
  crossFieldRules: [
    {
      id: 'min_flow_lt_max_flow',
      fields: ['min_flow_temperature_c', 'max_flow_temperature_c'],
      validate: (values) => {
        const minFlow = Number(values.min_flow_temperature_c)
        const maxFlow = Number(values.max_flow_temperature_c)
        if (minFlow >= maxFlow) {
          return `Minimum flow temperature (${minFlow} °C) must be less than Maximum flow temperature (${maxFlow} °C)`
        }
        return null
      },
    },
  ],
}

export const P2X_DEFINITION: AssetTypeDefinition = {
  type: 'P2X',
  label: 'P2X electrolyser',
  shortLabel: 'P2X',
  carrier: 'gas',
  description: 'Power-to-X electrolyser converting surplus electricity into storable fuel.',
  defaultCapacityKw: 100,
  defaultEfficiency: 0.68,
  creatable: false,
  fields: [
    {
      key: 'rated_input_power_kw',
      label: 'Rated input power',
      kind: 'number',
      unit: 'kW',
      min: 1,
      max: 100000,
      step: 1,
      required: true,
      defaultValue: 100,
      section: 'Sizing',
    },
    {
      key: 'conversion_efficiency_pct',
      label: 'Conversion efficiency',
      kind: 'number',
      unit: '%',
      min: 20,
      max: 95,
      step: 0.5,
      required: true,
      defaultValue: 68,
      section: 'Performance',
    },
    {
      key: 'min_load_pct',
      label: 'Minimum load',
      kind: 'number',
      unit: '%',
      min: 0,
      max: 100,
      step: 1,
      required: true,
      defaultValue: 15,
      section: 'Control',
    },
    {
      key: 'storage_capacity_kg',
      label: 'Storage capacity',
      kind: 'number',
      unit: 'kg',
      min: 0,
      max: 100000,
      step: 1,
      required: true,
      defaultValue: 50,
      section: 'Sizing',
    },
    {
      key: 'electrolyser_type',
      label: 'Electrolyser technology',
      kind: 'select',
      required: true,
      defaultValue: 'PEM',
      options: [
        { value: 'PEM', label: 'PEM' },
        { value: 'ALKALINE', label: 'Alkaline' },
        { value: 'SOEC', label: 'SOEC' },
      ],
      section: 'Performance',
    },
  ],
}

export const BUILTIN_ASSET_DEFINITIONS: readonly AssetTypeDefinition[] = [
  SOLAR_PV_DEFINITION,
  SOLAR_THERMAL_DEFINITION,
  BATTERY_DEFINITION,
  EV_CHARGER_DEFINITION,
  HEAT_PUMP_DEFINITION,
  THERMAL_STORAGE_DEFINITION,
  BOILER_DEFINITION,
  CHP_DEFINITION,
  P2X_DEFINITION,
]

// ── Registry ──────────────────────────────────────────────────────────────────

function normalizeAssetType(type: string): string {
  return type.trim().toUpperCase()
}

const registryByType = new Map<string, AssetTypeDefinition>()
const aliasToCanonical = new Map<string, string>()

function indexDefinition(definition: AssetTypeDefinition): void {
  const canonical = normalizeAssetType(definition.type)
  registryByType.set(canonical, definition)
  for (const alias of definition.aliases ?? []) {
    aliasToCanonical.set(normalizeAssetType(alias), canonical)
  }
}

for (const def of BUILTIN_ASSET_DEFINITIONS) {
  indexDefinition(def)
}

/** Look up a registered asset definition by canonical type or alias (case-insensitive). */
export function getAssetDefinition(assetType: string): AssetTypeDefinition | undefined {
  const key = normalizeAssetType(assetType)
  const canonical = aliasToCanonical.get(key) ?? key
  return registryByType.get(canonical)
}

/** Return all registered asset type definitions in registration order. */
export function listAssetDefinitions(): readonly AssetTypeDefinition[] {
  return [...registryByType.values()]
}

/**
 * Register a new (or override an existing) asset type definition so the
 * inspector can immediately render and validate forms for it without new form code.
 * Returns a cleanup function that restores the previous registry state.
 */
export function registerAssetDefinition(definition: AssetTypeDefinition): () => void {
  const canonical = normalizeAssetType(definition.type)
  const previous = registryByType.get(canonical)
  const previousAliases = new Map<string, string | undefined>()
  for (const alias of definition.aliases ?? []) {
    const normalizedAlias = normalizeAssetType(alias)
    previousAliases.set(normalizedAlias, aliasToCanonical.get(normalizedAlias))
  }

  indexDefinition(definition)

  return () => {
    if (previous) {
      registryByType.set(canonical, previous)
    } else {
      registryByType.delete(canonical)
    }
    for (const [alias, prevCanonical] of previousAliases) {
      if (prevCanonical !== undefined) {
        aliasToCanonical.set(alias, prevCanonical)
      } else {
        aliasToCanonical.delete(alias)
      }
    }
  }
}

// ── Defaults & Validation ─────────────────────────────────────────────────────

/** Build an initial value record from a definition's defaults plus any valid overrides. */
export function getDefaultAssetValues(
  definition: AssetTypeDefinition,
  overrides?: Readonly<Record<string, unknown>>,
): Record<string, AssetFieldValue> {
  const values: Record<string, AssetFieldValue> = {}
  for (const field of definition.fields) {
    const override = overrides?.[field.key]
    if (override === undefined || override === null) {
      values[field.key] = field.defaultValue
      continue
    }
    if (field.kind === 'number') {
      const parsed = typeof override === 'number' ? override : Number(String(override).trim())
      values[field.key] = Number.isFinite(parsed) ? parsed : field.defaultValue
    } else if (field.kind === 'boolean') {
      if (typeof override === 'boolean') {
        values[field.key] = override
      } else if (override === 'true' || override === 'false') {
        values[field.key] = override === 'true'
      } else {
        values[field.key] = field.defaultValue
      }
    } else {
      const str = String(override)
      values[field.key] = str !== '' ? str : field.defaultValue
    }
  }
  return values
}

/**
 * Pure validator for any `AssetTypeDefinition`.
 * Returns normalized typed values, per-field error messages naming the field,
 * limit, and unit, and cross-field form-level errors.
 */
export function validateAssetConfig(
  definition: AssetTypeDefinition,
  rawValues: Readonly<Record<string, unknown>>,
): AssetValidationResult {
  const values: Record<string, AssetFieldValue> = {}
  const fieldErrors: Record<string, string> = {}
  const formErrors: string[] = []
  const invalidFields = new Set<string>()

  for (const field of definition.fields) {
    const raw = rawValues[field.key]

    if (field.kind === 'number') {
      const isEmpty = raw === undefined || raw === null || (typeof raw === 'string' && raw.trim() === '')
      if (isEmpty) {
        if (field.required) {
          fieldErrors[field.key] = `${field.label} is required`
          invalidFields.add(field.key)
        }
        continue
      }

      const num = typeof raw === 'number' ? raw : Number(String(raw).trim())
      if (!Number.isFinite(num)) {
        fieldErrors[field.key] = `${field.label} must be a valid number`
        invalidFields.add(field.key)
        continue
      }

      if (field.integer && !Number.isInteger(num)) {
        fieldErrors[field.key] = `${field.label} must be a whole number`
        invalidFields.add(field.key)
        continue
      }

      if (field.min !== undefined && field.max !== undefined && (num < field.min || num > field.max)) {
        const unitSuffix = field.unit ? ` ${field.unit}` : ''
        fieldErrors[field.key] = `${field.label} must be between ${field.min} and ${field.max}${unitSuffix}`
        invalidFields.add(field.key)
        continue
      }

      if (field.min !== undefined && num < field.min) {
        fieldErrors[field.key] = `${field.label} must be at least ${withUnit(field.min, field.unit)}`
        invalidFields.add(field.key)
        continue
      }

      if (field.max !== undefined && num > field.max) {
        fieldErrors[field.key] = `${field.label} must be at most ${withUnit(field.max, field.unit)}`
        invalidFields.add(field.key)
        continue
      }

      values[field.key] = num
      continue
    }

    if (field.kind === 'select') {
      const isEmpty = raw === undefined || raw === null || String(raw).trim() === ''
      if (isEmpty) {
        if (field.required) {
          fieldErrors[field.key] = `${field.label} is required`
          invalidFields.add(field.key)
        }
        continue
      }
      const str = String(raw)
      if (field.options && !field.options.some((opt) => opt.value === str)) {
        fieldErrors[field.key] = `${field.label} must be one of the available options`
        invalidFields.add(field.key)
        continue
      }
      values[field.key] = str
      continue
    }

    // boolean
    if (typeof raw === 'boolean') {
      values[field.key] = raw
    } else if (raw === undefined || raw === null) {
      if (field.required) {
        fieldErrors[field.key] = `${field.label} is required`
        invalidFields.add(field.key)
      } else {
        values[field.key] = Boolean(field.defaultValue)
      }
    } else if (raw === 'true' || raw === 'false') {
      values[field.key] = raw === 'true'
    } else {
      fieldErrors[field.key] = `${field.label} must be enabled or disabled`
      invalidFields.add(field.key)
    }
  }

  for (const rule of definition.crossFieldRules ?? []) {
    const implicated = rule.fields ?? []
    const missingOrErrored = implicated.some((key) => fieldErrors[key] !== undefined || values[key] === undefined)
    if (implicated.length > 0 && missingOrErrored) {
      continue
    }
    const error = rule.validate(values, definition)
    if (error) {
      formErrors.push(error)
      for (const key of implicated) {
        invalidFields.add(key)
      }
    }
  }

  return {
    valid: Object.keys(fieldErrors).length === 0 && formErrors.length === 0,
    values,
    fieldErrors,
    formErrors,
    invalidFields,
  }
}

/**
 * Adapter helper for legacy numeric `FieldDef`-shaped arrays (such as the
 * building-panel persisted parameter schemas) so they render and validate
 * through the same generic `AssetDefinitionForm`.
 */
export function assetDefinitionFromNumericFields(config: {
  readonly type: string
  readonly label: string
  readonly shortLabel: string
  readonly carrier: AssetCarrier
  readonly description: string
  readonly fields: readonly {
    readonly key: string
    readonly label: string
    readonly unit: string
    readonly min: number
    readonly max: number
    readonly step: number
    readonly hint?: string
  }[]
  readonly defaults?: Readonly<Record<string, number>>
  readonly crossFieldRules?: readonly AssetCrossFieldRule[]
}): AssetTypeDefinition {
  return {
    type: config.type,
    label: config.label,
    shortLabel: config.shortLabel,
    carrier: config.carrier,
    description: config.description,
    fields: config.fields.map((field) => ({
      key: field.key,
      label: field.label,
      kind: 'number' as const,
      unit: field.unit || undefined,
      min: field.min,
      max: field.max,
      step: field.step,
      required: true,
      defaultValue: config.defaults?.[field.key] ?? field.min,
      hint: field.hint,
    })),
    crossFieldRules: config.crossFieldRules,
  }
}
