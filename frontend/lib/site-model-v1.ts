import type {
  GridCanvasAnnotation,
  GridCanvasCustomEdge,
  GridCanvasNodeSize,
  GridCanvasPosition,
  GridCanvasState,
  GridCanvasTool,
} from '@/types/environment-metadata'

export const SITE_MODEL_SCHEMA_VERSION = '1.0' as const
export const VIEW_LAYOUTS_SCHEMA_VERSION = '1.0' as const
export const GRID_CANVAS_STATE_V3_LAYOUT_VERSION = 3 as const

export type FieldValueType = 'number' | 'boolean'

export type EnergyCarrier =
  | 'electricity'
  | 'heat'
  | 'cooling'
  | 'gas'
  | 'hydrogen'
  | 'mobility'

export const ASSET_TYPES = [
  'SOLAR_PV',
  'SOLAR_THERMAL',
  'BATTERY',
  'EV_CHARGER',
  'HEAT_PUMP',
  'THERMAL_STORAGE',
  'BOILER',
  'CHP',
  'P2X',
  'GRID',
  'BUILDING',
  'ELECTRICITY_DEMAND',
  'HEAT_DEMAND',
  'BUS',
] as const

export type AssetTypeV1 = (typeof ASSET_TYPES)[number]

export const CONNECTION_TYPES = [
  'ELECTRIC_AC',
  'ELECTRIC_DC',
  'THERMAL_HEAT',
  'THERMAL_COOLING',
  'FUEL_GAS',
  'HYDROGEN',
] as const

export type ConnectionTypeV1 = (typeof CONNECTION_TYPES)[number]

export type CableType = 'overhead' | 'underground' | 'submarine'
export type ViewName = 'schematic' | 'map'

export interface FieldSpec {
  readonly key: string
  readonly value_type: FieldValueType
  readonly unit: string
  readonly min: number | null
  readonly max: number | null
  readonly required: boolean
}

export interface AssetTypeSpec {
  readonly type: AssetTypeV1
  readonly label: string
  readonly carriers: readonly EnergyCarrier[]
  readonly fields: readonly FieldSpec[]
}

export interface ConnectionTypeSpec {
  readonly type: ConnectionTypeV1
  readonly label: string
  readonly carrier: EnergyCarrier
  readonly fields: readonly FieldSpec[]
}

export type ParamValue = number | boolean | string

export interface SiteAssetV1 {
  id: string
  asset_type: AssetTypeV1
  name: string
  params: Record<string, ParamValue>
  building_id?: string
}

export interface SiteConnectionV1 {
  id: string
  connection_type: ConnectionTypeV1
  source_id: string
  target_id: string
  source_terminal?: string
  target_terminal?: string
  label?: string
  params: Record<string, ParamValue>
}

export interface SiteModelV1 {
  schema_version: typeof SITE_MODEL_SCHEMA_VERSION
  site_id: string
  name: string
  country: string
  grid_import_limit_kw: number
  grid_export_limit_kw: number
  assets: SiteAssetV1[]
  connections: SiteConnectionV1[]
}

export interface SiteModelInput {
  site_id: string
  name: string
  country: string
  grid_import_limit_kw: number
  grid_export_limit_kw: number
  assets?: SiteAssetV1[]
  connections?: SiteConnectionV1[]
}

export interface Point2D {
  x: number
  y: number
}

export interface NodeSize2D {
  width: number
  height?: number
}

export interface SchematicViewport {
  zoom: number
  center: Point2D
}

export interface SchematicViewLayout {
  nodePositions: Record<string, Point2D>
  buildingNodePositions: Record<string, Point2D>
  nodeSizes: Record<string, NodeSize2D>
  edgeWaypoints: Record<string, Point2D[]>
  annotations: GridCanvasAnnotation[]
  activeTool: GridCanvasTool
  viewport?: SchematicViewport
  deletedEdgeIds: string[]
  deletedNodeIds: string[]
  expandedBuildingId: number | null
  gridScaleMeters?: number
  dismissedSuggestions?: string[]
  sourceVersion?: 1 | 2
  sourceLayoutVersion?: number
  preservedEdgeFields?: Record<string, Record<string, unknown>>
  preservedV3Fields?: Record<string, unknown>
}

export interface GeoPoint {
  lat: number
  lon: number
}

export interface MapViewport {
  zoom: number
  center: GeoPoint
  pitch?: number
  bearing?: number
}

export interface MapViewLayout {
  nodeCoordinates: Record<string, GeoPoint>
  edgeRoutes?: Record<string, GeoPoint[]>
  viewport?: MapViewport
}

export interface ViewLayoutsV1 {
  schema_version: typeof VIEW_LAYOUTS_SCHEMA_VERSION
  views: {
    schematic?: SchematicViewLayout
    map?: MapViewLayout
  }
}

export interface SiteDocumentV1 {
  siteModel: SiteModelV1
  layouts: ViewLayoutsV1
}

export interface ValidationIssue {
  path: string
  code: string
  message: string
  severity: 'error' | 'warning'
}

export interface ValidationResult {
  valid: boolean
  errors: ValidationIssue[]
  warnings: ValidationIssue[]
}

export type GridCanvasStateV3Input = Partial<GridCanvasState> &
  Record<string, unknown>

export type GridCanvasStateV3Output = GridCanvasState & Record<string, unknown>

function numField(
  key: string,
  unit: string,
  min: number,
  max: number,
  required = false,
): FieldSpec {
  return { key, value_type: 'number', unit, min, max, required }
}

function boolField(key: string, required = false): FieldSpec {
  return { key, value_type: 'boolean', unit: 'bool', min: null, max: null, required }
}

export const ASSET_TYPE_SPECS: Readonly<Record<AssetTypeV1, AssetTypeSpec>> = {
  SOLAR_PV: {
    type: 'SOLAR_PV',
    label: 'Solar PV',
    carriers: ['electricity'],
    fields: [
      numField('capacity_kwp', 'kWp', 0, 100_000, true),
      numField('tilt_deg', 'deg', 0, 90),
      numField('azimuth_deg', 'deg', 0, 360),
      numField('inverter_efficiency_pct', '%', 50, 100),
    ],
  },
  SOLAR_THERMAL: {
    type: 'SOLAR_THERMAL',
    label: 'Solar Thermal',
    carriers: ['heat'],
    fields: [
      numField('capacity_kw_th', 'kW_th', 0, 50_000, true),
      numField('collector_area_m2', 'm2', 0, 100_000),
      numField('efficiency_pct', '%', 10, 100),
    ],
  },
  BATTERY: {
    type: 'BATTERY',
    label: 'Battery Storage (BESS)',
    carriers: ['electricity'],
    fields: [
      numField('power_kw', 'kW', 0, 100_000, true),
      numField('storage_kwh', 'kWh', 0, 1_000_000, true),
      numField('round_trip_efficiency_pct', '%', 50, 100),
      numField('soc_min_pct', '%', 0, 100),
      numField('soc_max_pct', '%', 0, 100),
      numField('initial_soc_pct', '%', 0, 100),
    ],
  },
  EV_CHARGER: {
    type: 'EV_CHARGER',
    label: 'EV Charger',
    carriers: ['electricity', 'mobility'],
    fields: [
      numField('max_power_kw', 'kW', 0, 5_000, true),
      numField('connector_count', 'count', 1, 500, true),
      numField('efficiency_pct', '%', 50, 100),
      boolField('v2g_enabled'),
    ],
  },
  HEAT_PUMP: {
    type: 'HEAT_PUMP',
    label: 'Heat Pump',
    carriers: ['electricity', 'heat', 'cooling'],
    fields: [
      numField('thermal_capacity_kw', 'kW_th', 0, 50_000, true),
      numField('cop_nominal', 'COP', 1, 8, true),
      numField('electric_capacity_kw', 'kW', 0, 25_000),
    ],
  },
  THERMAL_STORAGE: {
    type: 'THERMAL_STORAGE',
    label: 'Thermal Energy Storage',
    carriers: ['heat'],
    fields: [
      numField('storage_kwh_th', 'kWh_th', 0, 500_000, true),
      numField('max_power_kw_th', 'kW_th', 0, 50_000, true),
      numField('standby_loss_pct_per_day', '%/day', 0, 50),
      numField('temp_min_c', 'degC', 0, 100),
      numField('temp_max_c', 'degC', 20, 120),
    ],
  },
  BOILER: {
    type: 'BOILER',
    label: 'Boiler',
    carriers: ['gas', 'heat'],
    fields: [
      numField('thermal_capacity_kw', 'kW_th', 0, 50_000, true),
      numField('efficiency_pct', '%', 50, 105, true),
    ],
  },
  CHP: {
    type: 'CHP',
    label: 'Combined Heat and Power (CHP)',
    carriers: ['gas', 'electricity', 'heat'],
    fields: [
      numField('electric_capacity_kw', 'kW', 0, 50_000, true),
      numField('thermal_capacity_kw', 'kW_th', 0, 100_000, true),
      numField('electric_efficiency_pct', '%', 15, 65),
      numField('thermal_efficiency_pct', '%', 20, 80),
    ],
  },
  P2X: {
    type: 'P2X',
    label: 'Power-to-X (Electrolyzer / P2G)',
    carriers: ['electricity', 'hydrogen', 'heat'],
    fields: [
      numField('electric_input_kw', 'kW', 0, 100_000, true),
      numField('conversion_efficiency_pct', '%', 30, 95, true),
      numField('storage_kwh', 'kWh', 0, 1_000_000),
    ],
  },
  GRID: {
    type: 'GRID',
    label: 'Grid Connection Point',
    carriers: ['electricity'],
    fields: [
      numField('import_limit_kw', 'kW', 0, 500_000, true),
      numField('export_limit_kw', 'kW', 0, 500_000, true),
      numField('voltage_kv', 'kV', 0.23, 400),
    ],
  },
  BUILDING: {
    type: 'BUILDING',
    label: 'Building',
    carriers: ['electricity', 'heat', 'cooling'],
    fields: [
      numField('floor_area_m2', 'm2', 1, 1_000_000, true),
      numField('height_m', 'm', 1, 300),
      numField('peak_electric_demand_kw', 'kW', 0, 50_000),
      numField('peak_heat_demand_kw', 'kW_th', 0, 50_000),
    ],
  },
  ELECTRICITY_DEMAND: {
    type: 'ELECTRICITY_DEMAND',
    label: 'Electricity Demand',
    carriers: ['electricity'],
    fields: [
      numField('annual_demand_kwh', 'kWh/yr', 0, 100_000_000, true),
      numField('peak_demand_kw', 'kW', 0, 50_000),
    ],
  },
  HEAT_DEMAND: {
    type: 'HEAT_DEMAND',
    label: 'Heat Demand',
    carriers: ['heat'],
    fields: [
      numField('annual_demand_kwh_th', 'kWh_th/yr', 0, 100_000_000, true),
      numField('peak_demand_kw_th', 'kW_th', 0, 50_000),
      numField('supply_temp_c', 'degC', 20, 120),
    ],
  },
  BUS: {
    type: 'BUS',
    label: 'Energy Bus / Busbar',
    carriers: ['electricity'],
    fields: [
      numField('rated_power_kw', 'kW', 0, 500_000, true),
      numField('voltage_kv', 'kV', 0.23, 400),
    ],
  },
}

function connectionFields(
  maxCapacityKw: number,
  maxLengthM: number,
  voltageRangeKv?: readonly [number, number],
): readonly FieldSpec[] {
  const fields: FieldSpec[] = [
    numField('rated_capacity_kw', 'kW', 0, maxCapacityKw, true),
    numField('length_m', 'm', 0, maxLengthM),
    numField('loss_pct', '%', 0, 100),
    boolField('bidirectional'),
  ]
  if (voltageRangeKv) {
    fields.push(numField('voltage_kv', 'kV', voltageRangeKv[0], voltageRangeKv[1]))
  }
  return fields
}

export const CONNECTION_TYPE_SPECS: Readonly<
  Record<ConnectionTypeV1, ConnectionTypeSpec>
> = {
  ELECTRIC_AC: {
    type: 'ELECTRIC_AC',
    label: 'AC Electrical Feeder / Cable',
    carrier: 'electricity',
    fields: connectionFields(500_000, 100_000, [0.23, 400]),
  },
  ELECTRIC_DC: {
    type: 'ELECTRIC_DC',
    label: 'DC Electrical Link',
    carrier: 'electricity',
    fields: connectionFields(500_000, 100_000, [0.012, 100]),
  },
  THERMAL_HEAT: {
    type: 'THERMAL_HEAT',
    label: 'Thermal Heating Pipe',
    carrier: 'heat',
    fields: connectionFields(200_000, 50_000),
  },
  THERMAL_COOLING: {
    type: 'THERMAL_COOLING',
    label: 'Thermal Cooling Pipe',
    carrier: 'cooling',
    fields: connectionFields(200_000, 50_000),
  },
  FUEL_GAS: {
    type: 'FUEL_GAS',
    label: 'Gas Pipeline',
    carrier: 'gas',
    fields: connectionFields(500_000, 100_000),
  },
  HYDROGEN: {
    type: 'HYDROGEN',
    label: 'Hydrogen Pipeline',
    carrier: 'hydrogen',
    fields: connectionFields(500_000, 100_000),
  },
}

const VALID_TOOLS = new Set<string>(['select', 'text', 'shape', 'arrow'])
const VALID_CABLE_TYPES = new Set<string>(['overhead', 'underground', 'submarine'])

const FORBIDDEN_SITE_MODEL_KEYS = new Set<string>([
  'nodePositions',
  'buildingNodePositions',
  'nodeSizes',
  'edgeWaypoints',
  'waypoints',
  'annotations',
  'viewport',
  'activeTool',
  'selectedTool',
  'deletedEdgeIds',
  'deletedNodeIds',
  'expandedBuildingId',
  'grid_scale_meters',
  'dismissed_suggestions',
  'preservedV3Fields',
  'preservedEdgeFields',
  'node_positions',
  'building_node_positions',
  'node_sizes',
  'edge_waypoints',
])

const KNOWN_V3_TOP_LEVEL_KEYS = new Set<string>([
  'version',
  'layoutVersion',
  'buildingNodePositions',
  'nodePositions',
  'nodeSizes',
  'customEdges',
  'deletedEdgeIds',
  'deletedNodeIds',
  'expandedBuildingId',
  'selectedTool',
  'annotations',
  'grid_scale_meters',
  'dismissed_suggestions',
  'viewport',
])

const KNOWN_V3_EDGE_KEYS = new Set<string>([
  'id',
  'source',
  'sourceHandle',
  'target',
  'targetHandle',
  'distance_meters',
  'label',
  'cable_type',
  'voltage_level',
  'max_capacity_kw',
  'waypoints',
])

const CARRIER_TO_CONNECTION_TYPE: Readonly<Record<string, ConnectionTypeV1>> = {
  electricity: 'ELECTRIC_AC',
  electric: 'ELECTRIC_AC',
  electric_ac: 'ELECTRIC_AC',
  ac: 'ELECTRIC_AC',
  electric_dc: 'ELECTRIC_DC',
  dc: 'ELECTRIC_DC',
  heat: 'THERMAL_HEAT',
  thermal: 'THERMAL_HEAT',
  thermal_heat: 'THERMAL_HEAT',
  cooling: 'THERMAL_COOLING',
  thermal_cooling: 'THERMAL_COOLING',
  gas: 'FUEL_GAS',
  fuel_gas: 'FUEL_GAS',
  natural_gas: 'FUEL_GAS',
  hydrogen: 'HYDROGEN',
  h2: 'HYDROGEN',
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function requireFiniteNumber(value: unknown, label: string): number {
  if (!isFiniteNumber(value)) {
    throw new Error(`${label} must be a finite number`)
  }
  return Object.is(value, -0) ? 0 : value
}

function requireNonNegativeNumber(value: unknown, label: string): number {
  const num = requireFiniteNumber(value, label)
  if (num < 0) {
    throw new Error(`${label} must be >= 0, got ${num}`)
  }
  return num
}

function requirePositiveNumber(value: unknown, label: string): number {
  const num = requireFiniteNumber(value, label)
  if (num <= 0) {
    throw new Error(`${label} must be > 0, got ${num}`)
  }
  return num
}

function deepClone<T>(value: T): T {
  if (value === null || typeof value !== 'object') {
    return value
  }
  if (Array.isArray(value)) {
    return value.map((item) => deepClone(item)) as unknown as T
  }
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
    if (v !== undefined) {
      out[k] = deepClone(v)
    }
  }
  return out as T
}

function validatePoint2D(value: unknown, label: string): Point2D {
  if (!isPlainRecord(value)) {
    throw new Error(`${label} must be an object with x and y coordinates`)
  }
  return {
    x: requireFiniteNumber(value.x, `${label}.x`),
    y: requireFiniteNumber(value.y, `${label}.y`),
  }
}

function validateNodeSize2D(value: unknown, label: string): NodeSize2D {
  if (!isPlainRecord(value)) {
    throw new Error(`${label} must be an object with width`)
  }
  const size: NodeSize2D = {
    width: requirePositiveNumber(value.width, `${label}.width`),
  }
  if (value.height !== undefined) {
    size.height = requirePositiveNumber(value.height, `${label}.height`)
  }
  return size
}

function validateGeoPoint(value: unknown, label: string): GeoPoint {
  if (!isPlainRecord(value)) {
    throw new Error(`${label} must be an object with lat and lon`)
  }
  const lat = requireFiniteNumber(value.lat, `${label}.lat`)
  const lon = requireFiniteNumber(value.lon, `${label}.lon`)
  if (lat < -90 || lat > 90) {
    throw new Error(`${label}.lat must be in [-90, 90], got ${lat}`)
  }
  if (lon < -180 || lon > 180) {
    throw new Error(`${label}.lon must be in [-180, 180], got ${lon}`)
  }
  return { lat, lon }
}

function validateAnnotation(value: unknown, label: string): GridCanvasAnnotation {
  if (!isPlainRecord(value)) {
    throw new Error(`${label} must be an object`)
  }
  if (typeof value.id !== 'string' || !value.id) {
    throw new Error(`${label}.id must be a non-empty string`)
  }
  if (value.type === 'text') {
    if (typeof value.text !== 'string') {
      throw new Error(`${label}.text must be a string`)
    }
    return {
      id: value.id,
      type: 'text',
      position: validatePoint2D(value.position, `${label}.position`),
      text: value.text,
    }
  }
  if (value.type === 'highlight') {
    if (!isPlainRecord(value.size)) {
      throw new Error(`${label}.size must be an object`)
    }
    const result: Extract<GridCanvasAnnotation, { type: 'highlight' }> = {
      id: value.id,
      type: 'highlight',
      position: validatePoint2D(value.position, `${label}.position`),
      size: {
        width: requirePositiveNumber(value.size.width, `${label}.size.width`),
        height: requirePositiveNumber(value.size.height, `${label}.size.height`),
      },
    }
    if (value.label !== undefined) {
      if (typeof value.label !== 'string') {
        throw new Error(`${label}.label must be a string`)
      }
      result.label = value.label
    }
    return result
  }
  if (value.type === 'arrow') {
    if (typeof value.source !== 'string' || !value.source) {
      throw new Error(`${label}.source must be a non-empty string`)
    }
    if (typeof value.target !== 'string' || !value.target) {
      throw new Error(`${label}.target must be a non-empty string`)
    }
    const result: Extract<GridCanvasAnnotation, { type: 'arrow' }> = {
      id: value.id,
      type: 'arrow',
      source: value.source,
      target: value.target,
    }
    if (value.label !== undefined) {
      if (typeof value.label !== 'string') {
        throw new Error(`${label}.label must be a string`)
      }
      result.label = value.label
    }
    return result
  }
  throw new Error(`${label}.type unsupported: ${String(value.type)}`)
}

function validateSchematicViewport(
  value: unknown,
  label: string,
): SchematicViewport {
  if (!isPlainRecord(value)) {
    throw new Error(`${label} must be an object`)
  }
  return {
    zoom: requirePositiveNumber(value.zoom, `${label}.zoom`),
    center: validatePoint2D(value.center, `${label}.center`),
  }
}

function validateSchematicLayout(raw: unknown): SchematicViewLayout {
  if (!isPlainRecord(raw)) {
    throw new Error('schematic layout must be an object')
  }
  const rawNodePositions = raw.nodePositions ?? {}
  const rawBuildingPositions = raw.buildingNodePositions ?? {}
  const rawNodeSizes = raw.nodeSizes ?? {}
  const rawEdgeWaypoints = raw.edgeWaypoints ?? {}
  const rawAnnotations = raw.annotations ?? []
  const activeTool = raw.activeTool ?? 'select'

  if (typeof activeTool !== 'string' || !VALID_TOOLS.has(activeTool)) {
    throw new Error(`schematic.activeTool invalid: ${String(activeTool)}`)
  }
  if (!isPlainRecord(rawNodePositions)) {
    throw new Error('schematic.nodePositions must be an object')
  }
  if (!isPlainRecord(rawBuildingPositions)) {
    throw new Error('schematic.buildingNodePositions must be an object')
  }
  if (!isPlainRecord(rawNodeSizes)) {
    throw new Error('schematic.nodeSizes must be an object')
  }
  if (!isPlainRecord(rawEdgeWaypoints)) {
    throw new Error('schematic.edgeWaypoints must be an object')
  }
  if (!Array.isArray(rawAnnotations)) {
    throw new Error('schematic.annotations must be an array')
  }

  const nodePositions: Record<string, Point2D> = {}
  for (const [id, pos] of Object.entries(rawNodePositions)) {
    nodePositions[id] = validatePoint2D(pos, `schematic.nodePositions[${id}]`)
  }

  const buildingNodePositions: Record<string, Point2D> = {}
  for (const [id, pos] of Object.entries(rawBuildingPositions)) {
    buildingNodePositions[id] = validatePoint2D(
      pos,
      `schematic.buildingNodePositions[${id}]`,
    )
  }

  const nodeSizes: Record<string, NodeSize2D> = {}
  for (const [id, size] of Object.entries(rawNodeSizes)) {
    nodeSizes[id] = validateNodeSize2D(size, `schematic.nodeSizes[${id}]`)
  }

  const edgeWaypoints: Record<string, Point2D[]> = {}
  for (const [edgeId, pts] of Object.entries(rawEdgeWaypoints)) {
    if (!Array.isArray(pts)) {
      throw new Error(`schematic.edgeWaypoints[${edgeId}] must be an array`)
    }
    edgeWaypoints[edgeId] = pts.map((pt, idx) =>
      validatePoint2D(pt, `schematic.edgeWaypoints[${edgeId}][${idx}]`),
    )
  }

  const annotations = rawAnnotations.map((item, idx) =>
    validateAnnotation(item, `schematic.annotations[${idx}]`),
  )

  const deletedEdgeIds = raw.deletedEdgeIds ?? []
  const deletedNodeIds = raw.deletedNodeIds ?? []
  if (
    !Array.isArray(deletedEdgeIds) ||
    !deletedEdgeIds.every((item): item is string => typeof item === 'string')
  ) {
    throw new Error('schematic.deletedEdgeIds must be an array of strings')
  }
  if (
    !Array.isArray(deletedNodeIds) ||
    !deletedNodeIds.every((item): item is string => typeof item === 'string')
  ) {
    throw new Error('schematic.deletedNodeIds must be an array of strings')
  }

  const expandedBuildingId =
    raw.expandedBuildingId === undefined ? null : raw.expandedBuildingId
  if (
    expandedBuildingId !== null &&
    (typeof expandedBuildingId !== 'number' ||
      !Number.isInteger(expandedBuildingId))
  ) {
    throw new Error('schematic.expandedBuildingId must be an integer or null')
  }

  const layout: SchematicViewLayout = {
    nodePositions,
    buildingNodePositions,
    nodeSizes,
    edgeWaypoints,
    annotations,
    activeTool: activeTool as GridCanvasTool,
    deletedEdgeIds: [...deletedEdgeIds],
    deletedNodeIds: [...deletedNodeIds],
    expandedBuildingId,
  }

  if (raw.viewport !== undefined) {
    layout.viewport = validateSchematicViewport(
      raw.viewport,
      'schematic.viewport',
    )
  }
  if (raw.gridScaleMeters !== undefined) {
    layout.gridScaleMeters = requirePositiveNumber(
      raw.gridScaleMeters,
      'schematic.gridScaleMeters',
    )
  }
  if (raw.dismissedSuggestions !== undefined) {
    if (
      !Array.isArray(raw.dismissedSuggestions) ||
      !raw.dismissedSuggestions.every(
        (item): item is string => typeof item === 'string',
      )
    ) {
      throw new Error('schematic.dismissedSuggestions must be an array of strings')
    }
    layout.dismissedSuggestions = [...raw.dismissedSuggestions]
  }
  if (raw.sourceVersion !== undefined) {
    if (raw.sourceVersion !== 1 && raw.sourceVersion !== 2) {
      throw new Error('schematic.sourceVersion must be 1 or 2')
    }
    layout.sourceVersion = raw.sourceVersion
  }
  if (raw.sourceLayoutVersion !== undefined) {
    if (
      typeof raw.sourceLayoutVersion !== 'number' ||
      !Number.isInteger(raw.sourceLayoutVersion)
    ) {
      throw new Error('schematic.sourceLayoutVersion must be an integer')
    }
    layout.sourceLayoutVersion = raw.sourceLayoutVersion
  }
  if (raw.preservedEdgeFields !== undefined) {
    if (!isPlainRecord(raw.preservedEdgeFields)) {
      throw new Error('schematic.preservedEdgeFields must be an object')
    }
    layout.preservedEdgeFields = deepClone(
      raw.preservedEdgeFields as Record<string, Record<string, unknown>>,
    )
  }
  if (raw.preservedV3Fields !== undefined) {
    if (!isPlainRecord(raw.preservedV3Fields)) {
      throw new Error('schematic.preservedV3Fields must be an object')
    }
    layout.preservedV3Fields = deepClone(raw.preservedV3Fields)
  }

  return layout
}

function validateMapLayout(raw: unknown): MapViewLayout {
  if (!isPlainRecord(raw)) {
    throw new Error('map layout must be an object')
  }
  const rawCoords = raw.nodeCoordinates ?? {}
  if (!isPlainRecord(rawCoords)) {
    throw new Error('map.nodeCoordinates must be an object')
  }
  const nodeCoordinates: Record<string, GeoPoint> = {}
  for (const [id, pt] of Object.entries(rawCoords)) {
    nodeCoordinates[id] = validateGeoPoint(pt, `map.nodeCoordinates[${id}]`)
  }

  const layout: MapViewLayout = { nodeCoordinates }

  if (raw.edgeRoutes !== undefined) {
    if (!isPlainRecord(raw.edgeRoutes)) {
      throw new Error('map.edgeRoutes must be an object')
    }
    const edgeRoutes: Record<string, GeoPoint[]> = {}
    for (const [edgeId, route] of Object.entries(raw.edgeRoutes)) {
      if (!Array.isArray(route)) {
        throw new Error(`map.edgeRoutes[${edgeId}] must be an array`)
      }
      edgeRoutes[edgeId] = route.map((pt, idx) =>
        validateGeoPoint(pt, `map.edgeRoutes[${edgeId}][${idx}]`),
      )
    }
    layout.edgeRoutes = edgeRoutes
  }

  if (raw.viewport !== undefined) {
    if (!isPlainRecord(raw.viewport)) {
      throw new Error('map.viewport must be an object')
    }
    const viewport: MapViewport = {
      zoom: requireNonNegativeNumber(raw.viewport.zoom, 'map.viewport.zoom'),
      center: validateGeoPoint(raw.viewport.center, 'map.viewport.center'),
    }
    if (raw.viewport.pitch !== undefined) {
      viewport.pitch = requireFiniteNumber(raw.viewport.pitch, 'map.viewport.pitch')
    }
    if (raw.viewport.bearing !== undefined) {
      viewport.bearing = requireFiniteNumber(
        raw.viewport.bearing,
        'map.viewport.bearing',
      )
    }
    layout.viewport = viewport
  }

  return layout
}

export function canonicalJson(value: unknown): string {
  if (value === null) {
    return 'null'
  }
  if (typeof value === 'boolean' || typeof value === 'string') {
    return JSON.stringify(value)
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      throw new Error(`Cannot canonicalize non-finite number: ${String(value)}`)
    }
    return JSON.stringify(Object.is(value, -0) ? 0 : value)
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(',')}]`
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, v]) => v !== undefined)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    return `{${entries
      .map(([k, v]) => `${JSON.stringify(k)}:${canonicalJson(v)}`)
      .join(',')}}`
  }
  throw new Error(`Unsupported value type for canonical JSON: ${typeof value}`)
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
])

function utf8ToBytes(text: string): Uint8Array {
  const bytes: number[] = []
  for (let i = 0; i < text.length; i += 1) {
    let code = text.charCodeAt(i)
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
      const next = text.charCodeAt(i + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        code = ((code - 0xd800) << 10) + (next - 0xdc00) + 0x10000
        i += 1
      }
    }
    if (code < 0x80) {
      bytes.push(code)
    } else if (code < 0x800) {
      bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f))
    } else if (code < 0x10000) {
      bytes.push(
        0xe0 | (code >> 12),
        0x80 | ((code >> 6) & 0x3f),
        0x80 | (code & 0x3f),
      )
    } else {
      bytes.push(
        0xf0 | (code >> 18),
        0x80 | ((code >> 12) & 0x3f),
        0x80 | ((code >> 6) & 0x3f),
        0x80 | (code & 0x3f),
      )
    }
  }
  return new Uint8Array(bytes)
}

function rotr(value: number, shift: number): number {
  return (value >>> shift) | (value << (32 - shift))
}

function sha256Hex(text: string): string {
  const msg = utf8ToBytes(text)
  const bitLen = msg.length * 8
  const paddedLen = Math.ceil((msg.length + 9) / 64) * 64
  const padded = new Uint8Array(paddedLen)
  padded.set(msg)
  padded[msg.length] = 0x80

  const view = new DataView(padded.buffer)
  const highBits = Math.floor(bitLen / 0x100000000)
  const lowBits = bitLen >>> 0
  view.setUint32(paddedLen - 8, highBits, false)
  view.setUint32(paddedLen - 4, lowBits, false)

  let h0 = 0x6a09e667
  let h1 = 0xbb67ae85
  let h2 = 0x3c6ef372
  let h3 = 0xa54ff53a
  let h4 = 0x510e527f
  let h5 = 0x9b05688c
  let h6 = 0x1f83d9ab
  let h7 = 0x5be0cd19

  const w = new Uint32Array(64)

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false)
    }
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3)
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10)
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0
    }

    let a = h0
    let b = h1
    let c = h2
    let d = h3
    let e = h4
    let f = h5
    let g = h6
    let h = h7

    for (let i = 0; i < 64; i += 1) {
      const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
      const ch = (e & f) ^ (~e & g)
      const temp1 = (h + s1 + ch + SHA256_K[i] + w[i]) >>> 0
      const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (s0 + maj) >>> 0

      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }

    h0 = (h0 + a) >>> 0
    h1 = (h1 + b) >>> 0
    h2 = (h2 + c) >>> 0
    h3 = (h3 + d) >>> 0
    h4 = (h4 + e) >>> 0
    h5 = (h5 + f) >>> 0
    h6 = (h6 + g) >>> 0
    h7 = (h7 + h) >>> 0
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((word) => word.toString(16).padStart(8, '0'))
    .join('')
}

export function computeSiteModelFingerprint(model: SiteModelV1): string {
  return sha256Hex(canonicalJson(model))
}

export function createSiteModel(input: SiteModelInput): SiteModelV1 {
  if (typeof input.site_id !== 'string' || !input.site_id.trim()) {
    throw new Error('site_id must be a non-empty string')
  }
  if (typeof input.name !== 'string' || !input.name.trim()) {
    throw new Error('name must be a non-empty string')
  }
  if (typeof input.country !== 'string' || !input.country.trim()) {
    throw new Error('country must be a non-empty string')
  }

  return {
    schema_version: SITE_MODEL_SCHEMA_VERSION,
    site_id: input.site_id,
    name: input.name,
    country: input.country,
    grid_import_limit_kw: requireNonNegativeNumber(
      input.grid_import_limit_kw,
      'grid_import_limit_kw',
    ),
    grid_export_limit_kw: requireNonNegativeNumber(
      input.grid_export_limit_kw,
      'grid_export_limit_kw',
    ),
    assets: deepClone(input.assets ?? []),
    connections: deepClone(input.connections ?? []),
  }
}

export function createViewLayouts(input?: {
  schematic?: Partial<SchematicViewLayout>
  map?: Partial<MapViewLayout>
}): ViewLayoutsV1 {
  const views: ViewLayoutsV1['views'] = {}
  if (input?.schematic !== undefined) {
    views.schematic = validateSchematicLayout(input.schematic)
  }
  if (input?.map !== undefined) {
    views.map = validateMapLayout(input.map)
  }
  return {
    schema_version: VIEW_LAYOUTS_SCHEMA_VERSION,
    views,
  }
}

function scanForbiddenLayoutKeys(
  node: unknown,
  path: string,
  issues: ValidationIssue[],
): void {
  if (Array.isArray(node)) {
    node.forEach((item, idx) =>
      scanForbiddenLayoutKeys(item, `${path}[${idx}]`, issues),
    )
    return
  }
  if (isPlainRecord(node)) {
    for (const [key, val] of Object.entries(node)) {
      const childPath = path ? `${path}.${key}` : key
      if (FORBIDDEN_SITE_MODEL_KEYS.has(key)) {
        issues.push({
          path: childPath,
          code: 'FORBIDDEN_LAYOUT_FIELD',
          message: `Layout key "${key}" must not appear in SiteModelV1`,
          severity: 'error',
        })
      }
      scanForbiddenLayoutKeys(val, childPath, issues)
    }
  }
}

function validateParamsAgainstSpecs(
  params: unknown,
  specs: readonly FieldSpec[],
  path: string,
  errors: ValidationIssue[],
  warnings: ValidationIssue[],
  requireRequiredFields: boolean,
): void {
  if (!isPlainRecord(params)) {
    errors.push({
      path,
      code: 'INVALID_PARAMS',
      message: 'params must be an object',
      severity: 'error',
    })
    return
  }

  for (const spec of specs) {
    const fieldPath = `${path}.${spec.key}`
    const val = params[spec.key]
    if (val === undefined || val === null) {
      if (spec.required) {
        const target = requireRequiredFields ? errors : warnings
        target.push({
          path: fieldPath,
          code: 'MISSING_REQUIRED_FIELD',
          message: `Missing required field "${spec.key}" (${spec.unit})`,
          severity: requireRequiredFields ? 'error' : 'warning',
        })
      }
      continue
    }

    if (spec.value_type === 'boolean') {
      if (typeof val !== 'boolean') {
        errors.push({
          path: fieldPath,
          code: 'INVALID_FIELD_TYPE',
          message: `Field "${spec.key}" must be a boolean`,
          severity: 'error',
        })
      }
    } else {
      if (!isFiniteNumber(val)) {
        errors.push({
          path: fieldPath,
          code: 'NON_FINITE_NUMBER',
          message: `Field "${spec.key}" (${spec.unit}) must be a finite number`,
          severity: 'error',
        })
        continue
      }
      if (spec.min !== null && val < spec.min) {
        errors.push({
          path: fieldPath,
          code: 'BELOW_MIN',
          message: `Field "${spec.key}" (${val} ${spec.unit}) is below minimum ${spec.min}`,
          severity: 'error',
        })
      }
      if (spec.max !== null && val > spec.max) {
        errors.push({
          path: fieldPath,
          code: 'ABOVE_MAX',
          message: `Field "${spec.key}" (${val} ${spec.unit}) exceeds maximum ${spec.max}`,
          severity: 'error',
        })
      }
    }
  }
}

export function validateSiteModel(
  model: unknown,
  options?: { requireConnectionCapacity?: boolean },
): ValidationResult {
  const requireConnectionCapacity = options?.requireConnectionCapacity ?? true
  const errors: ValidationIssue[] = []
  const warnings: ValidationIssue[] = []

  if (!isPlainRecord(model)) {
    errors.push({
      path: '',
      code: 'INVALID_MODEL',
      message: 'SiteModelV1 must be an object',
      severity: 'error',
    })
    return { valid: false, errors, warnings }
  }

  if (model.schema_version !== SITE_MODEL_SCHEMA_VERSION) {
    errors.push({
      path: 'schema_version',
      code: 'INVALID_SCHEMA_VERSION',
      message: `Expected schema_version "${SITE_MODEL_SCHEMA_VERSION}"`,
      severity: 'error',
    })
  }

  for (const field of ['site_id', 'name', 'country'] as const) {
    const val = model[field]
    if (typeof val !== 'string' || !val.trim()) {
      errors.push({
        path: field,
        code: 'MISSING_STRING',
        message: `${field} must be a non-empty string`,
        severity: 'error',
      })
    }
  }

  for (const field of ['grid_import_limit_kw', 'grid_export_limit_kw'] as const) {
    const val = model[field]
    if (!isFiniteNumber(val) || val < 0) {
      errors.push({
        path: field,
        code: 'INVALID_GRID_LIMIT',
        message: `${field} must be a finite number >= 0 kW`,
        severity: 'error',
      })
    }
  }

  scanForbiddenLayoutKeys(model, '', errors)

  const seenAssetIds = new Set<string>()
  if (!Array.isArray(model.assets)) {
    errors.push({
      path: 'assets',
      code: 'INVALID_ASSETS',
      message: 'assets must be an array',
      severity: 'error',
    })
  } else {
    model.assets.forEach((asset, idx) => {
      const prefix = `assets[${idx}]`
      if (!isPlainRecord(asset)) {
        errors.push({
          path: prefix,
          code: 'INVALID_ASSET',
          message: 'asset entry must be an object',
          severity: 'error',
        })
        return
      }
      if (typeof asset.id !== 'string' || !asset.id.trim()) {
        errors.push({
          path: `${prefix}.id`,
          code: 'INVALID_ASSET_ID',
          message: 'asset id must be a non-empty string',
          severity: 'error',
        })
      } else if (seenAssetIds.has(asset.id)) {
        errors.push({
          path: `${prefix}.id`,
          code: 'DUPLICATE_ASSET_ID',
          message: `Duplicate asset id "${asset.id}"`,
          severity: 'error',
        })
      } else {
        seenAssetIds.add(asset.id)
      }

      if (
        typeof asset.asset_type !== 'string' ||
        !(asset.asset_type in ASSET_TYPE_SPECS)
      ) {
        errors.push({
          path: `${prefix}.asset_type`,
          code: 'UNKNOWN_ASSET_TYPE',
          message: `Unknown asset_type "${String(asset.asset_type)}"`,
          severity: 'error',
        })
      } else {
        const spec = ASSET_TYPE_SPECS[asset.asset_type as AssetTypeV1]
        validateParamsAgainstSpecs(
          asset.params ?? {},
          spec.fields,
          `${prefix}.params`,
          errors,
          warnings,
          true,
        )
      }
    })
  }

  const seenConnIds = new Set<string>()
  if (!Array.isArray(model.connections)) {
    errors.push({
      path: 'connections',
      code: 'INVALID_CONNECTIONS',
      message: 'connections must be an array',
      severity: 'error',
    })
  } else {
    model.connections.forEach((conn, idx) => {
      const prefix = `connections[${idx}]`
      if (!isPlainRecord(conn)) {
        errors.push({
          path: prefix,
          code: 'INVALID_CONNECTION',
          message: 'connection entry must be an object',
          severity: 'error',
        })
        return
      }
      if (typeof conn.id !== 'string' || !conn.id.trim()) {
        errors.push({
          path: `${prefix}.id`,
          code: 'INVALID_CONNECTION_ID',
          message: 'connection id must be a non-empty string',
          severity: 'error',
        })
      } else if (seenConnIds.has(conn.id)) {
        errors.push({
          path: `${prefix}.id`,
          code: 'DUPLICATE_CONNECTION_ID',
          message: `Duplicate connection id "${conn.id}"`,
          severity: 'error',
        })
      } else {
        seenConnIds.add(conn.id)
      }

      for (const ep of ['source_id', 'target_id'] as const) {
        const epVal = conn[ep]
        if (typeof epVal !== 'string' || !epVal.trim()) {
          errors.push({
            path: `${prefix}.${ep}`,
            code: 'INVALID_ENDPOINT',
            message: `${ep} must be a non-empty string`,
            severity: 'error',
          })
        }
      }

      if (
        typeof conn.connection_type !== 'string' ||
        !(conn.connection_type in CONNECTION_TYPE_SPECS)
      ) {
        errors.push({
          path: `${prefix}.connection_type`,
          code: 'UNKNOWN_CONNECTION_TYPE',
          message: `Unknown connection_type "${String(conn.connection_type)}"`,
          severity: 'error',
        })
      } else {
        const spec = CONNECTION_TYPE_SPECS[conn.connection_type as ConnectionTypeV1]
        validateParamsAgainstSpecs(
          conn.params ?? {},
          spec.fields,
          `${prefix}.params`,
          errors,
          warnings,
          requireConnectionCapacity,
        )
      }
    })
  }

  return {
    valid: errors.length === 0,
    errors,
    warnings,
  }
}

export function validateViewLayouts(layouts: unknown): ViewLayoutsV1 {
  if (!isPlainRecord(layouts)) {
    throw new Error('ViewLayoutsV1 must be an object')
  }
  if (layouts.schema_version !== VIEW_LAYOUTS_SCHEMA_VERSION) {
    throw new Error(
      `Expected view layouts schema_version "${VIEW_LAYOUTS_SCHEMA_VERSION}"`,
    )
  }
  if (!isPlainRecord(layouts.views)) {
    throw new Error('layouts.views must be an object')
  }
  const views: ViewLayoutsV1['views'] = {}
  if (layouts.views.schematic !== undefined) {
    views.schematic = validateSchematicLayout(layouts.views.schematic)
  }
  if (layouts.views.map !== undefined) {
    views.map = validateMapLayout(layouts.views.map)
  }
  return {
    schema_version: VIEW_LAYOUTS_SCHEMA_VERSION,
    views,
  }
}

export function updateViewLayout(
  document: SiteDocumentV1,
  viewName: 'schematic',
  updater: (current: SchematicViewLayout) => SchematicViewLayout,
): SiteDocumentV1
export function updateViewLayout(
  document: SiteDocumentV1,
  viewName: 'map',
  updater: (current: MapViewLayout) => MapViewLayout,
): SiteDocumentV1
export function updateViewLayout(
  document: SiteDocumentV1,
  viewName: ViewName,
  updater:
    | ((current: SchematicViewLayout) => SchematicViewLayout)
    | ((current: MapViewLayout) => MapViewLayout),
): SiteDocumentV1 {
  const siteModel = deepClone(document.siteModel)
  const layouts = validateViewLayouts(document.layouts)
  const nextViews: ViewLayoutsV1['views'] = deepClone(layouts.views)

  if (viewName === 'schematic') {
    const current: SchematicViewLayout = nextViews.schematic
      ? deepClone(nextViews.schematic)
      : {
          nodePositions: {},
          buildingNodePositions: {},
          nodeSizes: {},
          edgeWaypoints: {},
          annotations: [],
          activeTool: 'select',
          deletedEdgeIds: [],
          deletedNodeIds: [],
          expandedBuildingId: null,
        }
    const updated = (
      updater as (current: SchematicViewLayout) => SchematicViewLayout
    )(current)
    nextViews.schematic = validateSchematicLayout(updated)
  } else {
    const current: MapViewLayout = nextViews.map
      ? deepClone(nextViews.map)
      : { nodeCoordinates: {} }
    const updated = (updater as (current: MapViewLayout) => MapViewLayout)(
      current,
    )
    nextViews.map = validateMapLayout(updated)
  }

  return {
    siteModel,
    layouts: {
      schema_version: VIEW_LAYOUTS_SCHEMA_VERSION,
      views: nextViews,
    },
  }
}

function inferConnectionType(edge: Record<string, unknown>): ConnectionTypeV1 {
  if (typeof edge.carrier === 'string') {
    const normalized = edge.carrier.trim().toLowerCase()
    if (normalized in CARRIER_TO_CONNECTION_TYPE) {
      return CARRIER_TO_CONNECTION_TYPE[normalized]
    }
  }
  if (
    typeof edge.connection_type === 'string' &&
    edge.connection_type in CONNECTION_TYPE_SPECS
  ) {
    return edge.connection_type as ConnectionTypeV1
  }
  return 'ELECTRIC_AC'
}

export function fromGridCanvasStateV3(
  siteInput: SiteModelInput,
  gridCanvasStateV3: GridCanvasStateV3Input | null | undefined,
): SiteDocumentV1 {
  const state: Record<string, unknown> = gridCanvasStateV3
    ? { ...gridCanvasStateV3 }
    : {}

  if (
    state.layoutVersion !== undefined &&
    state.layoutVersion !== GRID_CANVAS_STATE_V3_LAYOUT_VERSION
  ) {
    throw new Error(
      `Unsupported grid_canvas_state layoutVersion: expected ${GRID_CANVAS_STATE_V3_LAYOUT_VERSION}, got ${String(state.layoutVersion)}`,
    )
  }

  const rawVersion = state.version ?? 1
  if (rawVersion !== 1 && rawVersion !== 2) {
    throw new Error(
      `Unsupported grid_canvas_state version: ${String(rawVersion)}`,
    )
  }
  const sourceVersion: 1 | 2 = rawVersion

  const rawTool =
    state.selectedTool ??
    (state.activeTool !== undefined ? state.activeTool : 'select')
  if (typeof rawTool !== 'string' || !VALID_TOOLS.has(rawTool)) {
    throw new Error(`Invalid grid_canvas_state tool: ${String(rawTool)}`)
  }

  const rawCustomEdges = state.customEdges ?? []
  if (!Array.isArray(rawCustomEdges)) {
    throw new Error('grid_canvas_state.customEdges must be an array')
  }

  const connections: SiteConnectionV1[] = deepClone(siteInput.connections ?? [])
  const existingIds = new Set(connections.map((conn) => conn.id))
  const edgeWaypoints: Record<string, Point2D[]> = {}
  const preservedEdgeFields: Record<string, Record<string, unknown>> = {}

  rawCustomEdges.forEach((rawEdge, idx) => {
    if (!isPlainRecord(rawEdge)) {
      throw new Error(`customEdges[${idx}] must be an object`)
    }
    const id = rawEdge.id
    const source = rawEdge.source
    const sourceHandle = rawEdge.sourceHandle
    const target = rawEdge.target
    const targetHandle = rawEdge.targetHandle

    for (const [fieldName, fieldVal] of [
      ['id', id],
      ['source', source],
      ['sourceHandle', sourceHandle],
      ['target', target],
      ['targetHandle', targetHandle],
    ] as const) {
      if (typeof fieldVal !== 'string' || !fieldVal) {
        throw new Error(
          `customEdges[${idx}].${fieldName} must be a non-empty string`,
        )
      }
    }

    const params: Record<string, ParamValue> = {}
    if (rawEdge.distance_meters !== undefined) {
      params.length_m = requireNonNegativeNumber(
        rawEdge.distance_meters,
        `customEdges[${idx}].distance_meters`,
      )
    }
    if (rawEdge.max_capacity_kw !== undefined) {
      params.rated_capacity_kw = requireNonNegativeNumber(
        rawEdge.max_capacity_kw,
        `customEdges[${idx}].max_capacity_kw`,
      )
    }
    if (rawEdge.voltage_level !== undefined) {
      params.voltage_kv = requirePositiveNumber(
        rawEdge.voltage_level,
        `customEdges[${idx}].voltage_level`,
      )
    }
    if (rawEdge.cable_type !== undefined) {
      if (
        typeof rawEdge.cable_type !== 'string' ||
        !VALID_CABLE_TYPES.has(rawEdge.cable_type)
      ) {
        throw new Error(
          `customEdges[${idx}].cable_type invalid: ${String(rawEdge.cable_type)}`,
        )
      }
      params.cable_type = rawEdge.cable_type
    }

    if (rawEdge.waypoints !== undefined) {
      if (!Array.isArray(rawEdge.waypoints)) {
        throw new Error(`customEdges[${idx}].waypoints must be an array`)
      }
      edgeWaypoints[id as string] = rawEdge.waypoints.map((wp, wpIdx) =>
        validatePoint2D(wp, `customEdges[${idx}].waypoints[${wpIdx}]`),
      )
    }

    const extraEdge: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(rawEdge)) {
      if (!KNOWN_V3_EDGE_KEYS.has(k) && v !== undefined) {
        extraEdge[k] = deepClone(v)
      }
    }
    if (Object.keys(extraEdge).length > 0) {
      preservedEdgeFields[id as string] = extraEdge
    }

    const conn: SiteConnectionV1 = {
      id: id as string,
      connection_type: inferConnectionType(rawEdge),
      source_id: source as string,
      source_terminal: sourceHandle as string,
      target_id: target as string,
      target_terminal: targetHandle as string,
      params,
    }
    if (rawEdge.label !== undefined) {
      if (typeof rawEdge.label !== 'string') {
        throw new Error(`customEdges[${idx}].label must be a string`)
      }
      conn.label = rawEdge.label
    }

    if (existingIds.has(conn.id)) {
      const existingIndex = connections.findIndex((item) => item.id === conn.id)
      connections[existingIndex] = conn
    } else {
      connections.push(conn)
      existingIds.add(conn.id)
    }
  })

  const preservedV3Fields: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(state)) {
    if (!KNOWN_V3_TOP_LEVEL_KEYS.has(k) && v !== undefined) {
      preservedV3Fields[k] = deepClone(v)
    }
  }

  const schematicRaw: Record<string, unknown> = {
    nodePositions: state.nodePositions ?? {},
    buildingNodePositions: state.buildingNodePositions ?? {},
    nodeSizes: state.nodeSizes ?? {},
    edgeWaypoints,
    annotations: state.annotations ?? [],
    activeTool: rawTool,
    deletedEdgeIds: state.deletedEdgeIds ?? [],
    deletedNodeIds: state.deletedNodeIds ?? [],
    expandedBuildingId:
      state.expandedBuildingId === undefined ? null : state.expandedBuildingId,
    sourceVersion,
    sourceLayoutVersion: GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
  }

  if (state.grid_scale_meters !== undefined) {
    schematicRaw.gridScaleMeters = state.grid_scale_meters
  }
  if (state.dismissed_suggestions !== undefined) {
    schematicRaw.dismissedSuggestions = state.dismissed_suggestions
  }
  if (state.viewport !== undefined) {
    schematicRaw.viewport = state.viewport
  }
  if (Object.keys(preservedEdgeFields).length > 0) {
    schematicRaw.preservedEdgeFields = preservedEdgeFields
  }
  if (Object.keys(preservedV3Fields).length > 0) {
    schematicRaw.preservedV3Fields = preservedV3Fields
  }

  const siteModel = createSiteModel({
    site_id: siteInput.site_id,
    name: siteInput.name,
    country: siteInput.country,
    grid_import_limit_kw: siteInput.grid_import_limit_kw,
    grid_export_limit_kw: siteInput.grid_export_limit_kw,
    assets: siteInput.assets,
    connections,
  })
  const layouts = createViewLayouts({
    schematic: schematicRaw as Partial<SchematicViewLayout>,
  })

  return { siteModel, layouts }
}

export function toGridCanvasStateV3(
  siteModel: SiteModelV1,
  layouts: ViewLayoutsV1,
): GridCanvasStateV3Output {
  const validatedLayouts = validateViewLayouts(layouts)
  const schematic = validatedLayouts.views.schematic

  const edgeWaypoints = schematic?.edgeWaypoints ?? {}
  const preservedEdgeFields = schematic?.preservedEdgeFields ?? {}

  const customEdges: Array<GridCanvasCustomEdge & Record<string, unknown>> =
    siteModel.connections.map((conn) => {
      const edge: GridCanvasCustomEdge & Record<string, unknown> = {
        id: conn.id,
        source: conn.source_id,
        sourceHandle: conn.source_terminal ?? 'default',
        target: conn.target_id,
        targetHandle: conn.target_terminal ?? 'default',
      }
      if (typeof conn.params.length_m === 'number') {
        edge.distance_meters = conn.params.length_m
      }
      if (conn.label !== undefined) {
        edge.label = conn.label
      }
      if (
        typeof conn.params.cable_type === 'string' &&
        VALID_CABLE_TYPES.has(conn.params.cable_type)
      ) {
        edge.cable_type = conn.params.cable_type as CableType
      }
      if (typeof conn.params.voltage_kv === 'number') {
        edge.voltage_level = conn.params.voltage_kv
      }
      if (typeof conn.params.rated_capacity_kw === 'number') {
        edge.max_capacity_kw = conn.params.rated_capacity_kw
      }
      if (conn.id in edgeWaypoints) {
        edge.waypoints = deepClone(edgeWaypoints[conn.id])
      }
      if (conn.id in preservedEdgeFields) {
        for (const [k, v] of Object.entries(preservedEdgeFields[conn.id])) {
          edge[k] = deepClone(v)
        }
      }
      return edge
    })

  const result: GridCanvasStateV3Output = {
    version: schematic?.sourceVersion ?? 1,
    layoutVersion: GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
    buildingNodePositions: deepClone(
      (schematic?.buildingNodePositions ?? {}) as Record<
        string,
        GridCanvasPosition
      >,
    ),
    nodePositions: deepClone(
      (schematic?.nodePositions ?? {}) as Record<string, GridCanvasPosition>,
    ),
    nodeSizes: deepClone(
      (schematic?.nodeSizes ?? {}) as Record<string, GridCanvasNodeSize>,
    ),
    customEdges,
    deletedEdgeIds: [...(schematic?.deletedEdgeIds ?? [])],
    deletedNodeIds: [...(schematic?.deletedNodeIds ?? [])],
    expandedBuildingId: schematic?.expandedBuildingId ?? null,
    selectedTool: schematic?.activeTool ?? 'select',
    annotations: deepClone(schematic?.annotations ?? []),
  }

  if (schematic?.gridScaleMeters !== undefined) {
    result.grid_scale_meters = schematic.gridScaleMeters
  }
  if (schematic?.dismissedSuggestions !== undefined) {
    result.dismissed_suggestions = [...schematic.dismissedSuggestions]
  }
  if (schematic?.viewport !== undefined) {
    result.viewport = deepClone(schematic.viewport)
  }
  if (schematic?.preservedV3Fields !== undefined) {
    for (const [k, v] of Object.entries(schematic.preservedV3Fields)) {
      result[k] = deepClone(v)
    }
  }

  return result
}
