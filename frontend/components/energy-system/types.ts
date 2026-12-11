export type ResultStatusTone = 'neutral' | 'success' | 'warning' | 'danger' | 'info'

export type EdgeFlowDirection = 'forward' | 'reverse' | 'bidirectional' | 'idle'

export interface DiagramNodeMetricInput {
  powerKw?: number | null
  energyKwh?: number | null
  socPct?: number | null
  selfConsumptionPct?: number | null
  selfSufficiencyPct?: number | null
  baselineDeltaPct?: number | null
  label?: string
}

export interface DiagramEdgeFlowInput {
  flowKw: number
  utilizationPct?: number | null
  direction?: EdgeFlowDirection
  carrier?: 'electricity' | 'heat' | 'conductor' | 'heat-conductor'
}

export interface DiagramRunKpis {
  selfConsumptionPct?: number | null
  selfSufficiencyPct?: number | null
  peakImportKw?: number | null
  gridImportKwh?: number | null
  gridExportKwh?: number | null
  baselineCostDeltaPct?: number | null
  baselinePeakDeltaPct?: number | null
  pvGenerationKw?: number | null
  batterySocPct?: number | null
  buildingDemandKw?: number | null
}

export interface SchematicRunResults {
  runId?: number | string
  label?: string
  kpis?: DiagramRunKpis | null
  nodeMetrics?: Record<string, DiagramNodeMetricInput>
  edgeFlows?: Record<string, DiagramEdgeFlowInput>
}

export interface NodeResultOverlay {
  primaryLabel: string
  secondaryLabel?: string
  deltaLabel?: string
  socPct?: number | null
  tone: ResultStatusTone
  metrics: DiagramNodeMetricInput
}

export interface EdgeResultOverlay {
  flowKw: number
  formattedFlow: string
  utilizationPct: number | null
  formattedUtilization?: string
  direction: EdgeFlowDirection
  tone: ResultStatusTone
}

export interface NodeState {
  enabled: boolean
  capacity_kw: number
  efficiency: number
  storage_kwh: number
  description?: string
  label?: string
  pv_factor?: number
  battery_scale?: number
  battery_rate?: number
  battery_use?: number
  soc_min?: number
  soc_max?: number
  initial_soc?: number
  end_soc?: number
  ramp_rate_kw?: number
  cycle_limit_per_day?: number
  charge_efficiency?: number
  discharge_efficiency?: number
  power_contract_kw?: number
  tilt_deg?: number
  azimuth_deg?: number
  demand_profile_file_name?: string
  demand_profile_file_path?: string
  pv_file_name?: string
  pv_file_path?: string
  building_parameter_file_name?: string
  building_parameter_file_path?: string
  soc_init_visible?: boolean
  ramp_visible?: boolean
}

export type EnergyNodeKind =
  | 'gridNode'
  | 'transformerNode'
  | 'feederNode'
  | 'buildingNode'
  | 'tapNode'
  | 'busBarNode'
  | 'zoneBoundaryNode'
  | 'textNoteNode'
  | 'highlightNode'
  | 'pvNode'
  | 'bessNode'
  | 'heatPumpNode'
  | 'boilerNode'
  | 'electricityDemandNode'
  | 'heatDemandNode'
  | 'lecNode'

export interface EnergyNodeData extends Record<string, unknown> {
  label: string
  kind: EnergyNodeKind
  enabled: boolean
  // Asset properties
  capacity_kw: number
  efficiency: number       // 0–1, relevant for heat pump / boiler / bess
  storage_kwh: number      // BESS only
  pv_factor?: number
  battery_scale?: number
  battery_rate?: number
  battery_use?: number
  soc_min?: number
  soc_max?: number
  initial_soc?: number
  end_soc?: number
  ramp_rate_kw?: number
  cycle_limit_per_day?: number
  charge_efficiency?: number
  discharge_efficiency?: number
  power_contract_kw?: number
  // Building demand (buildingNode only)
  heat_demand_kw: number
  elec_demand_kw: number
  buildingId?: number
  buildingType?: string
  floorAreaM2?: number
  assetBadges?: string[]
  assetRows?: Array<{ label: string; value: string }>
  expanded?: boolean
  connectedToNetwork?: boolean
  live_data_available?: boolean
  live_pv_generation_kw?: number | null
  live_battery_soc_pct?: number | null
  live_building_demand_kw?: number | null
  resultOverlay?: NodeResultOverlay
  // callbacks (set by the flow, not serialised)
  onToggle: (id: string) => void
  onSelect: (id: string) => void
  onOpenBuilding?: (buildingId: number) => void
  onToggleBuildingExpanded?: (buildingId: number) => void
}

export interface SimulationResult {
  status: 'success' | 'error'
  annual_pv_kwh: number
  annual_bess_cycles: number
  grid_import_kwh: number
  grid_export_kwh: number
  heat_pump_heat_kwh: number
  boiler_heat_kwh: number
  self_sufficiency_pct: number
  self_consumption_pct: number
  // 24-hour operation profiles (25 points, hours 0-24)
  bess_soc_24h: number[]
  pv_power_24h: number[]
  load_power_24h: number[]
  grid_power_24h: number[]    // positive = import, negative = export
  message?: string
}

export interface Scenario {
  id: string
  name: string
  hasPv: boolean
  hasBess: boolean
  hasHeatPump: boolean
  hasBoiler: boolean
  nodeStates: Record<string, NodeState>
  result: SimulationResult | null
  running: boolean
}

// ---------------------------------------------------------------------------
// TROEF Building Metadata Contract
// Canonical types for environment metadata persisted alongside each simulation
// environment. These are the authoritative shapes used for JSON round-trips and
// validated by the regression test in
// frontend/test/components/dashboard/building-workspace.test.tsx
// ---------------------------------------------------------------------------

/** A file uploaded to the asset store and persisted inside environment metadata. */
interface StoredUpload {
  fileName: string
  filePath: string
  uploadedAt?: string
}

/** Per-simulation KPI summary written back after a completed TROEF run. */
interface StoredTroefResultSummary {
  sc: number
  ss: number
  bess: number
  fp: number
  cap: number
  cost: number
  algorithm: string
  completedAt: string
}

/**
 * One simulation scenario row in its numeric/normalised form.
 * Note: the building-workspace UI uses a separate string-keyed `SimulationRow`
 * type for form state. This interface represents the persisted TROEF contract.
 */
interface TroefSimulationRow {
  id: string
  label: string
  pvFactor: number
  batFactor: number
  batCycle: number
  socMax: number
  socMin: number
  socLast: number
  simPowerUse: number
  simPowerContract: number
  batCap: number
  batLimRate: number
  batChEff: number
  batDischEff: number
  simYear?: number
  // dormant / hidden fields — must round-trip without being dropped
  batSocInit?: number
  batRamp?: number
}

interface BuildingInfo {
  name: string
  groupBuildingId: string
  address: string
  useThermalDemand: boolean
  parameterFileName: string
  parameterFilePath?: string
  weatherAddress: string
  retrofitPackage: string
  retrofitParameters: string
}

interface CanvasState {
  hasPv: boolean
  hasBess: boolean
  hasHeatPump: boolean
  hasBoiler: boolean
  nodeStates: Record<string, NodeState>
  nodePositions: Record<string, { x: number; y: number }>
}

interface AssetFiles {
  electricity_demand_csv?: StoredUpload
  pv_generation_csv?: StoredUpload
  building_parameter_csv?: StoredUpload
  day_ahead_price_csv?: StoredUpload
}

interface VisualizationRun {
  algorithm: string
  selectedKpis: string[]
  selectedIds?: string[]
  jobId?: string
  /** Backend EnvironmentRun.id, set after the run is created */
  runId?: number
}

export interface EnvironmentMetadata {
  building_info?: BuildingInfo
  canvas_state?: CanvasState
  asset_files?: AssetFiles
  simulation_rows?: TroefSimulationRow[]
  visualization_run?: VisualizationRun
  troef_results?: {
    bySimulationId: Record<string, StoredTroefResultSummary>
  }
}
