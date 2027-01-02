// AUTO-GENERATED FILE — DO NOT EDIT DIRECTLY.
// Source of truth: spec/openapi-core.json
// Generator: scripts/api_contract.py generate
// Contract SHA-256: 4c957695569601532067776f0a062cf5eda19a854e1aeafdfc0a95cd0279b92d

export const OPENAPI_CONTRACT_SHA256 = '4c957695569601532067776f0a062cf5eda19a854e1aeafdfc0a95cd0279b92d' as const

// ─── Component Schemas ──────────────────────────────────────────────────────

export interface AIDecisionOverrideRequest {
  new_parameters: Record<string, number>
  override_reason: string
}

export interface AIDecisionResponse {
  algorithm: string
  decision_timestamp: string
  decision_type: string
  human_override: boolean
  id: number
  input_data: Record<string, unknown>
  output_decision: Record<string, unknown>
  override_by_user_id: number | null
  override_reason: string | null
  simulation_id: number
  user_id: number
}

export interface AlgorithmComparisonDispatchResponse {
  milp: Record<string, number[]>
  mpc: Record<string, number[]>
  rule_based: Record<string, number[]>
  timestamps: string[]
}

export interface AlgorithmComparisonResponse {
  bat_capacity_kwh: number
  bat_power_kw: number
  building_id: number
  charge_efficiency: number
  completed_at: string | null
  created_at: string
  discharge_efficiency: number
  error_message: string | null
  id: number
  milp_kpis: Record<string, unknown> | null
  mpc_horizon_hours: number
  mpc_kpis: Record<string, unknown> | null
  mpc_step_hours: number
  power_contract_kw: number
  pv_factor: number
  rule_based_kpis: Record<string, unknown> | null
  soc_initial: number
  soc_max: number
  soc_min: number
  solve_time_s: number | null
  status: ComparisonStatus
  task_id: string | null
  year: number
}

export interface AlgorithmRecommendationResponse {
  algorithm: string
  confidence: number
  estimated_optimality_pct: number | null
  estimated_runtime_s: number | null
  is_recommended: boolean
  label: string
  rationale: string
  scope_compatibility: string
}

export interface AlgorithmResultSummary {
  cost_eur?: number | null
  curtailed_during_zero_export_kwh?: number | null
  error?: string | null
  grid_export_kwh?: number | null
  grid_import_kwh?: number | null
  grid_limit_breach_steps?: number | null
  max_import_utilization_pct?: number | null
  metadata?: Record<string, unknown>
  name: string
  peak_import_kw?: number | null
  rank?: number | null
  self_consumption_pct?: number | null
  self_sufficiency_pct?: number | null
  solve_time_s?: number | null
  status: string
  violations?: number | null
  zero_export_window_steps?: number | null
}

export interface AlgorithmSummary {
  algorithm_type: string
  algorithm_used: string
  constraints_satisfied: boolean
  objective: string
  optimality_gap_pct?: number | null
  solve_time_s?: number | null
  total_cost_eur?: number | null
  violations?: number
}

export interface ArtifactResponse {
  created_at: string
  error?: string | null
  experiment_id: number
  id: number
  method_version: string
  provider: string
  quality_summary?: Record<string, unknown> | null
  scope: string
  status: string
  target: string
  version: number
  workload: string
  workspace_id: number
}

export interface AssetCreate {
  asset_type: 'SOLAR_PV' | 'BATTERY' | 'EV_CHARGER' | 'HEAT_PUMP' | 'CHP' | 'BOILER' | 'SOLAR_THERMAL'
  building_id?: number | null
  capacity_kw: number
  efficiency?: number | null
  metadata?: Record<string, unknown> | null
  name: string
  storage_kwh?: number | null
}

export interface AssetResponse {
  asset_type: string
  building_id: number | null
  capacity_kw: number
  efficiency: number | null
  environment_id: number
  id: number
  metadata?: Record<string, unknown> | null
  name: string
  storage_kwh: number | null
}

export type AssetType = 'SOLAR_PV' | 'BATTERY' | 'EV_CHARGER' | 'HEAT_PUMP' | 'CHP' | 'BOILER' | 'SOLAR_THERMAL'

export interface BatteryFlowSeries {
  battery_to_demand: number[]
  battery_to_grid: number[]
  grid_to_battery: number[]
  pv_to_battery: number[]
}

export interface BatteryFlowsResponse {
  failed_hours: number
  flows: BatteryFlowSeries | null
  reason: 'community' | 'incomplete' | 'power_balance' | 'battery_energy' | 'both_directions' | null
}

export interface Body_upload_dataset_api_v1_datasets_post {
  category?: DatasetCategory
  description?: string | null
  file: string
  name: string
  tags?: string
}

export interface Body_upload_environment_building_parameters_file_api_v1_environments__environment_id__files_building_parameters_post {
  file: string
}

export interface Body_upload_environment_demand_file_api_v1_environments__environment_id__files_demand_post {
  file: string
}

export interface Body_upload_environment_pv_file_api_v1_environments__environment_id__files_pv_post {
  file: string
}

export interface BuildingCreate {
  building_type: 'RESIDENTIAL' | 'OFFICE' | 'SCHOOL' | 'RETAIL' | 'HOTEL' | 'WAREHOUSE' | 'PRODUCTION' | 'MIXED'
  connected_to_network?: boolean
  construction_year?: number | null
  cooling_demand_kwh_m2_yr?: number | null
  electricity_demand_kwh_m2_yr?: number | null
  floor_area_m2: number
  heating_demand_kwh_m2_yr?: number | null
  height_m?: number | null
  is_energy_hub?: boolean
  latitude?: number | null
  longitude?: number | null
  name: string
  num_floors?: number
}

export interface BuildingResponse {
  building_type: string
  connected_to_network: boolean
  construction_year: number | null
  cooling_demand_kwh_m2_yr: number | null
  electricity_demand_kwh_m2_yr: number | null
  environment_id: number
  floor_area_m2: number
  heating_demand_kwh_m2_yr: number | null
  height_m: number | null
  id: number
  is_energy_hub: boolean
  latitude: number | null
  longitude: number | null
  name: string
  num_floors: number
}

export interface ColumnQualityRead {
  column: string
  gap_count: number
  grade: 'excellent' | 'good' | 'fair' | 'poor'
  issues: DataQualityIssueRead[]
  missing_count: number
  missing_pct: number
  out_of_bounds_count: number
  quality_score: number
  spike_count: number
  stuck_points: number
  stuck_run_count: number
  total_points: number
}

export type ComparisonStatus = 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'

export interface ComplianceCheck {
  details?: string
  requirement: string
  status: string
}

export interface ComplianceChecklist {
  certification_status?: string
  checks?: ComplianceCheck[]
  last_review_date?: string | null
  regulation?: string
  risk_category?: string
}

export interface ComplianceChecklistResponse {
  certification_status?: string
  checks?: ComplianceCheck[]
  last_review_date?: string | null
  regulation?: string
  risk_category?: string
}

export interface ComplianceMetadata {
  algorithm: string
  completed_at?: string | null
  created_at?: string | null
  simulation_id: number
  status: string
  strategy_id: number
}

export interface ComplianceReportResponse {
  algorithm_summary: AlgorithmSummary
  compliance_checklist?: ComplianceChecklist
  extracted_rules?: ExtractedRulesSummary | null
  generated_at: string
  metadata: ComplianceMetadata
  override_history?: OverrideHistory | null
  report_id: string
  shap_summary?: ShapSummary | null
  simulation_id: number
}

export interface CounterfactualProposalCreate {
  baseline_experiment_id: number
  constraints?: Record<string, unknown>
  held_fixed?: Record<string, unknown>
  parameter_changes: Record<string, unknown>
}

export interface CounterfactualProposalResponse {
  baseline_experiment_id: number
  constraints: Record<string, unknown>
  content_hash: string
  created_at: string
  held_fixed: Record<string, unknown>
  id: number
  parameter_changes: Record<string, unknown>
  state: string
  version: number
}

export interface CounterfactualRequest {
  ev_load_profile?: number[] | null
  parameter: string
  value: number
}

export interface CounterfactualResponse {
  cost_delta: number
  cost_delta_pct: number
  counterfactual_cost: number
  counterfactual_params: Record<string, number>
  created_at: string
  id: number
  kpi_deltas: Record<string, number> | null
  original_cost: number
  original_params: Record<string, number>
  simulation_id: number
}

export interface DataQualityIssueRead {
  code: string
  column?: string | null
  count: number
  message: string
  severity: 'info' | 'warning' | 'critical'
}

export type DatasetCategory = 'DEMAND' | 'PV' | 'WEATHER' | 'TARIFF' | 'OTHER'

export interface DatasetInspectRead {
  category: DatasetCategory
  columns: string[]
  content_hash: string | null
  created_at: string
  deduplicated: boolean
  description: string | null
  file_path: string
  file_size_bytes: number
  file_type: FileType
  id: number
  in_use_by?: DatasetReferenceRead[]
  name: string
  previous_version_id: number | null
  row_count: number | null
  sample_rows: Record<string, string>[]
  tags?: string[]
  updated_at: string
  uploaded_by: number
  validation?: Record<string, unknown> | null
  version: number
  version_count: number
  workspace_id: number | null
}

export interface DatasetPreviewResponse {
  columns: string[]
  id: number
  name: string
  rows: Record<string, string>[]
  total_rows: number | null
}

export interface DatasetQualityCheckRequest {
  expected_interval_minutes?: number | null
  max_bound?: number | null
  min_bound?: number | null
  notify?: boolean
  spike_z_threshold?: number
  stuck_run_threshold?: number
  timestamps?: string[] | null
  values?: Array<number | null> | null
}

export interface DatasetQualityRead {
  checked_at: string
  columns: ColumnQualityRead[]
  columns_checked: number
  dataset_id: number
  dataset_name: string
  gap_count: number
  grade: 'excellent' | 'good' | 'fair' | 'poor'
  issues: DataQualityIssueRead[]
  missing_pct: number
  notifications_created?: number
  out_of_bounds_count: number
  overall_score: number
  spike_count: number
  stuck_points: number
  stuck_run_count: number
  total_rows: number
}

export interface DatasetReferenceRead {
  entity_id: number
  entity_type: string
  name?: string | null
  status?: string | null
}

export interface DatasetResponse {
  category: DatasetCategory
  content_hash?: string | null
  created_at: string
  deduplicated?: boolean
  description: string | null
  file_path: string
  file_size_bytes: number
  file_type: FileType
  id: number
  metadata_: Record<string, unknown> | null
  name: string
  previous_version_id?: number | null
  row_count: number | null
  tags: string[]
  updated_at: string
  uploaded_by: number
  version?: number
}

export interface DatasetVersionRead {
  content_hash?: string | null
  created_at: string
  deduplicated?: boolean
  file_path: string
  file_size_bytes: number
  id: number
  name: string
  previous_version_id?: number | null
  row_count: number | null
  uploaded_by: number
  version?: number
}

export interface EnvironmentCopy {
  name: string
}

export interface EnvironmentCreate {
  country?: 'NL' | 'SE' | 'BE'
  description?: string | null
  environment_type?: 'BUILDING' | 'LEC'
  latitude?: number | null
  longitude?: number | null
  name: string
}

export interface EnvironmentDetailResponse {
  country: string
  created_at: string
  description: string | null
  environment_type: string
  id: number
  latitude: number | null
  longitude: number | null
  map_required: boolean
  metadata?: Record<string, unknown> | null
  name: string
  status: string
  updated_at: string
  user_id: number
}

export interface EnvironmentFileListResponse {
  files: EnvironmentFileUploadResponse[]
}

export interface EnvironmentFileUploadResponse {
  category: string
  fileName: string
  filePath: string
  uploadedAt: string
}

export interface EnvironmentListItem {
  country: string
  created_at: string
  description: string | null
  environment_type: string
  experiment_count: number
  id: number
  latitude: number | null
  longitude: number | null
  metadata?: Record<string, unknown> | null
  name: string
  status: string
  updated_at: string
  user_id: number
}

export interface EnvironmentResponse {
  country: string
  created_at: string
  description: string | null
  environment_type: string
  id: number
  latitude: number | null
  longitude: number | null
  metadata?: Record<string, unknown> | null
  name: string
  status: string
  updated_at: string
  user_id: number
}

export interface EnvironmentRunCreate {
  algorithm: string
  input_metadata_snapshot?: Record<string, unknown>
  selected_simulation_ids?: string[]
  status?: SimulationStatus
}

export interface EnvironmentRunResponse {
  algorithm: string
  completed_at: string | null
  created_at: string
  environment_id: number
  error_message: string | null
  id: number
  input_metadata_snapshot: Record<string, unknown>
  result_summary: Record<string, unknown> | null
  selected_simulation_ids: string[]
  started_at: string | null
  status: SimulationStatus
  updated_at: string
}

export interface EnvironmentSimulationCreate {
  bess_factor?: number
  building_id?: number | null
  horizon_hours?: number
  lec_id?: number | null
  name: string
  power_contract_kw?: number | null
  pv_factor?: number
}

export interface EnvironmentSimulationResponse {
  algorithm_used: string | null
  bess_factor: number
  building_id: number | null
  building_name: string | null
  completed_at: string | null
  created_at: string
  error_message: string | null
  horizon_hours: number
  id: number
  kpis: Record<string, unknown> | null
  lec_id: number | null
  lec_name: string | null
  name: string
  power_contract_kw: number | null
  pv_factor: number
  sim_year: number | null
  solve_time_s: number | null
  started_at: string | null
  status: SimulationStatus
  strategy_id: number
}

export interface EnvironmentUpdate {
  country?: 'NL' | 'SE' | 'BE' | null
  description?: string | null
  environment_type?: 'BUILDING' | 'LEC' | null
  latitude?: number | null
  longitude?: number | null
  metadata?: Record<string, unknown> | null
  name?: string | null
  status?: 'DRAFT' | 'PUBLISHED' | null
}

export interface ExperimentCreate {
  algorithm_ids: string[]
  backtest_config?: Record<string, unknown> | null
  baseline_column?: string | null
  building_ids?: number[] | null
  covariate_columns?: string[]
  dataset_id?: number | null
  engine_id: string
  environment_id?: number | null
  forecast_horizon_days?: number
  forecast_horizon_steps?: number | null
  forecast_source_experiment_id?: number | null
  kpi_ids: string[]
  latitude?: number | null
  lec_id?: number | null
  longitude?: number | null
  metalearn_config?: Record<string, unknown> | null
  model_selection?: Record<string, string>
  name?: string
  optimization_scope?: string | null
  quantile_levels?: number[] | null
  robust_quantile?: string | null
  service: string
  target_column?: string | null
  target_role?: string | null
  time_series_inputs?: ExperimentTimeSeriesInput[]
  validation_window_days?: number | null
  weather_source?: string | null
}

export interface ExperimentOut {
  algorithm_ids: string[]
  baseline_column: string | null
  building_ids: number[]
  completed_at: string | null
  covariate_columns: string[]
  created_at: string
  dataset_id: number | null
  dataset_provenance?: Record<string, unknown> | null
  duration_sec: number | null
  engine_id: string
  environment_id: number | null
  error_message: string | null
  forecast_horizon_days: number
  forecast_horizon_steps: number | null
  forecast_source_experiment_id: number | null
  forecast_sources: Record<string, unknown> | null
  forecast_task_id: number | null
  forecast_type: string | null
  id: number
  kpi_ids: string[]
  lec_id: number | null
  logs?: string[]
  metalearn_config: Record<string, unknown> | null
  model_selection: Record<string, string>
  name: string
  optimization_scope: string | null
  parent_id: number | null
  progress_pct: number | null
  results?: Record<string, unknown> | null
  robust_quantile: string | null
  service: string
  started_at: string | null
  status: string
  target_column: string | null
  target_role: string | null
  task_id: string | null
  time_series_inputs: Record<string, unknown>[]
  validation_window_days: number | null
  weather_source: string | null
  workspace_id: number | null
}

export interface ExperimentRename {
  name: string
}

export interface ExperimentSummaryOut {
  algorithm_ids: string[]
  baseline_column: string | null
  building_ids: number[]
  completed_at: string | null
  covariate_columns: string[]
  created_at: string
  dataset_id: number | null
  dataset_provenance?: Record<string, unknown> | null
  duration_sec: number | null
  engine_id: string
  environment_id: number | null
  error_message: string | null
  forecast_horizon_days: number
  forecast_horizon_steps: number | null
  forecast_source_experiment_id: number | null
  forecast_sources: Record<string, unknown> | null
  forecast_task_id: number | null
  forecast_type: string | null
  id: number
  kpi_ids: string[]
  lec_id: number | null
  logs?: string[]
  metalearn_config: Record<string, unknown> | null
  model_selection: Record<string, string>
  name: string
  optimization_scope: string | null
  parent_id: number | null
  progress_pct: number | null
  results?: Record<string, unknown> | null
  robust_quantile: string | null
  service: string
  started_at: string | null
  status: string
  target_column: string | null
  target_role: string | null
  task_id: string | null
  time_series_inputs: Record<string, unknown>[]
  validation_window_days: number | null
  weather_source: string | null
  workspace_id: number | null
}

export interface ExperimentTimeSeriesInput {
  dataset_id: number
  role: string
  time_column: string
  value_column: string
}

export interface ExtractedRulesSummary {
  available: boolean
  fidelity_score?: number | null
  message?: string | null
  rules?: app__schemas__compliance__ExtractedRule[]
  total_rules?: number
}

export interface FeatureImportanceSummary {
  feature_name: string
  mean_importance: number
  rank: number
  std_importance: number
}

export type FileType = 'CSV' | 'EXCEL' | 'JSON'

export interface ForecastAccuracyPoint {
  count: number
  date: string
  mae: number | null
  smape: number | null
}

export interface ForecastAutoSelection {
  candidates: string[]
}

export interface ForecastBaselineSummary {
  baseline_mae: number
  column: string | null
  mae_delta: number
  mae_delta_ci95: [number, number]
  model_mae: number
  rows: number
  significant: boolean
}

export interface ForecastCheckpoint {
  file: string
  lookback_hours: number
  output_hours: number
  seed: number
  weather_aggregation: string
}

export interface ForecastCrawlRequest {
  features?: string[] | null
  horizon_hours?: number
  latitude?: number | null
  longitude?: number | null
  model?: 'knmi_seamless' | 'icon_seamless' | 'ecmwf_ifs025' | null
  provider?: 'open_meteo'
}

export interface ForecastEngineInfo {
  description: string
  id: string
  name: string
}

export interface ForecastGateSafeWeather {
  default_weather_source?: string | null
  description: string
  gate: string
  milestone: string
  timezone: string
  weather_sources?: ForecastWeatherSource[]
}

export interface ForecastModelCatalogResponse {
  auto: ForecastAutoSelection
  engines: ForecastEngineInfo[]
  models: ForecastModelInfo[]
}

export interface ForecastModelInfo {
  available: boolean
  checkpoints?: ForecastCheckpoint[] | null
  description: string
  engine_id: string
  gate_safe_weather?: ForecastGateSafeWeather | null
  id: string
  lookback: ForecastModelLookback | null
  name: string
  output_chunk_length?: number | null
  params: ForecastModelParam[]
  required_covariates?: string[]
  resolution_minutes?: number | null
  supports_quantiles: boolean
  training_period?: ForecastTrainingPeriod | null
  unavailable_reason: string | null
}

export interface ForecastModelLookback {
  default_days: number | null
  editable: boolean
  max_days: number
  min_days: number
}

export interface ForecastModelParam {
  default: number | string
  description: string
  key: string
  label: string
  max: number | null
  min: number | null
  options: ForecastModelParamOption[] | null
  step: number | null
  type: 'int' | 'float' | 'select'
}

export interface ForecastModelParamOption {
  label: string
  value: string
}

export interface ForecastRunProtocol {
  checkpoint: string
  gate_safe_weather: string
  issue: string
  model: string
  weather_day_d: string
  weather_lookback: string
  weather_source: string
  weather_source_label: string
}

export interface ForecastRunSummary {
  baseline?: ForecastBaselineSummary | null
  chosen_model_id: string | null
  completed_at: string | null
  created_at: string
  dataset_id?: number | null
  duration_sec: number | null
  error_message: string | null
  experiment_id: number
  fallback_reason: string | null
  forecast_type?: string | null
  horizon_hours?: number | null
  issue_lead_hours?: number | null
  metrics: Record<string, number> | null
  model_id: string
  model_label: string
  name: string
  primary_metric: string | null
  progress_pct: number | null
  protocol?: ForecastRunProtocol | null
  settings?: string | null
  status: string
  target_column?: string | null
  test_end?: string | null
  test_start?: string | null
  validation_days?: number | null
}

export interface ForecastSeriesPoint {
  timestamp: string
  value: number | null
}

export interface ForecastSeriesResponse {
  date: string
  first_date: string
  last_date: string
  next_date: string | null
  points: ForecastSeriesPoint[]
  prev_date: string | null
}

export interface ForecastTaskCreate {
  advanced_config?: Record<string, unknown>
  column_mappings?: Record<string, unknown>
  covariate_provider?: string | null
  covariate_provider_config?: Record<string, unknown>
  dataset_id?: number | null
  end_date?: string | null
  feature_pack?: string | null
  forecast_type: 'electric_demand' | 'pv_generation' | 'market_price' | 'heat_demand'
  historical_source?: Record<string, unknown>
  metrics?: Array<'mae' | 'rmse' | 'smape' | 'wql'>
  model_id?: string
  name: string
  primary_metric?: 'mae' | 'rmse' | 'smape' | 'wql' | null
  schedule_policy?: Record<string, unknown> | null
  selected_covariates?: string[]
  series_id_column?: string | null
  start_date?: string | null
  target_column?: string | null
  timestamp_column?: string | null
  use_multivariate?: boolean
  workspace_id?: number | null
}

export interface ForecastTaskResponse {
  advanced_config: Record<string, unknown>
  column_mappings: Record<string, unknown>
  covariate_provider: string | null
  covariate_provider_config: Record<string, unknown>
  created_at: string
  dataset_fingerprint: string | null
  dataset_id: number | null
  eda_profile: Record<string, unknown> | null
  end_date: string | null
  feature_pack: string | null
  forecast_type: 'electric_demand' | 'pv_generation' | 'market_price' | 'heat_demand'
  historical_source: Record<string, unknown>
  id: number
  latest_experiment?: Record<string, unknown> | null
  latest_experiment_id: number | null
  metrics: string[]
  model_id: string
  name: string
  owner_id: number
  primary_metric: string | null
  schedule_policy: Record<string, unknown> | null
  selected_covariates: string[]
  series_id_column: string | null
  start_date: string | null
  target_column: string | null
  timestamp_column: string | null
  updated_at: string
  use_multivariate: boolean
  workspace_id: number | null
}

export interface ForecastTaskUpdate {
  advanced_config?: Record<string, unknown> | null
  column_mappings?: Record<string, unknown> | null
  covariate_provider?: string | null
  covariate_provider_config?: Record<string, unknown> | null
  dataset_fingerprint?: string | null
  dataset_id?: number | null
  eda_profile?: Record<string, unknown> | null
  end_date?: string | null
  feature_pack?: string | null
  forecast_type?: 'electric_demand' | 'pv_generation' | 'market_price' | 'heat_demand' | null
  historical_source?: Record<string, unknown> | null
  metrics?: Array<'mae' | 'rmse' | 'smape' | 'wql'> | null
  model_id?: string | null
  name?: string | null
  primary_metric?: 'mae' | 'rmse' | 'smape' | 'wql' | null
  schedule_policy?: Record<string, unknown> | null
  selected_covariates?: string[] | null
  series_id_column?: string | null
  start_date?: string | null
  target_column?: string | null
  timestamp_column?: string | null
  use_multivariate?: boolean | null
  workspace_id?: number | null
}

export interface ForecastTrainingPeriod {
  end: string
  start: string
}

export interface ForecastWeatherSource {
  label: string
  value: string
}

export interface HTTPValidationError {
  detail?: ValidationError[]
}

export interface HistoricalCrawlRequest {
  attribute?: string | null
  broker_url?: string | null
  end_date: string
  endpoint: string
  entity_id?: string | null
  provider?: 'ioe'
  start_date: string
  tenant?: string | null
}

export interface HourlyExplanationResponse {
  context?: Record<string, unknown> | null
  explanation: string
  hour: number
  level: string
  shap_top_features?: string[] | null
  simulation_id: number
  template_used: string | null
  used_fallback: boolean
}

export type InviteStatus = 'PENDING' | 'ACCEPTED' | 'EXPIRED'

export interface LECCreate {
  description?: string | null
  name: string
  transformer_capacity_kw: number
}

export interface LECResponse {
  building_ids?: number[]
  created_at: string
  description: string | null
  environment_id: number
  id: number
  name: string
  topologies?: Record<string, Record<string, unknown>[]>
  transformer_capacity_kw: number
  updated_at: string
}

export interface ModelComparisonResponse {
  best_model?: string | null
  comparison_time_ms: number
  dataset: string
  models: Record<string, unknown>[]
}

export interface OverrideEntry {
  action?: string
  original_decision?: string | null
  reason?: string | null
  timestamp?: string | null
  user?: number | null
}

export interface OverrideHistory {
  available: boolean
  human_oversight_active?: boolean
  message?: string | null
  overrides?: OverrideEntry[]
  total_overrides?: number
}

export interface ProblemSummary {
  grid_limit_kw: number
  horizon_hours: number
  num_assets: number
}

export interface ProfileRequest {
  dataset_id?: number | null
  end_date?: string | null
  series_id_column?: string | null
  start_date?: string | null
  target_column?: string | null
  timestamp_column?: string | null
}

export interface RuleExtractionResponse {
  algorithm: string
  extraction_method: string
  fidelity_score?: number | null
  rules: app__services__rule_extraction_service__ExtractedRule[]
  simulation_id: number
  total_rules: number
}

export interface ScenarioCompareItem {
  id: number
  kpis: ScenarioKPIs
  name: string
  strategy: string
}

export interface ScenarioCompareResponse {
  scenarios: ScenarioCompareItem[]
}

export interface ScenarioCreate {
  name: string
  parameters?: ScenarioParameters | null
  strategy: 'SELF_CONSUMPTION' | 'MARKET_MAXIMIZER' | 'BALANCED'
}

export interface ScenarioKPIs {
  annual_revenue_eur: number
  co2_reduction_kg: number
  peak_reduction_pct: number
  risk_score: number
  self_consumption_rate: number
}

export interface ScenarioParameters {
  bess_factor?: number
  building_id?: number | null
  horizon_hours?: number
  lec_id?: number | null
  market_weight?: number
  power_contract_kw?: number | null
  price_assumption?: 'min' | 'avg' | 'max'
  pv_factor?: number
  scope?: 'BUILDING' | 'LEC'
  self_consumption_weight?: number
  sim_year?: number | null
}

export interface ScenarioRecommendationResponse {
  environment_id: number
  recommendations: AlgorithmRecommendationResponse[]
  scenario_summary: Record<string, unknown>
}

export interface ScenarioResponse {
  environment_id: number
  id: number
  name: string
  parameters: Record<string, unknown> | null
  results: ScenarioKPIs | null
  strategy: string
}

export interface ScheduleRequest {
  first_run_at: string
  repeat_every_days?: number | null
  timezone?: string
}

export interface ShapExplanationRequest {
  force_recompute?: boolean
  hours?: number[] | null
}

export interface ShapExplanationResponse {
  algorithm: string
  computation_time_s: number | null
  created_at: string
  expires_at: string | null
  feature_importance: Record<string, number>
  id: number
  shap_method: string
  simulation_id: number
  state_hash: string
  top_features: string[]
}

export interface ShapFeature {
  feature: string
  importance: number
}

export interface ShapSummary {
  available: boolean
  computed_at?: string | null
  disclaimer?: string
  message?: string | null
  method?: string
  top_features?: ShapFeature[]
}

export interface ShapSummaryResponse {
  algorithm: string
  created_at: string
  feature_summary: FeatureImportanceSummary[]
  num_hours_explained: number
  simulation_id: number
  total_computation_time_s: number | null
}

export interface SimulationComparisonRequest {
  algorithms: string[]
  grid_export_limit_profile_kw?: number[] | null
  grid_import_limit_profile_kw?: number[] | null
  grid_limit_kw?: number | null
  timeout_seconds?: number
  zero_export_hours?: number[] | null
}

export interface SimulationComparisonResponse {
  algorithms: AlgorithmResultSummary[]
  problem_summary: ProblemSummary
  simulation_id: number
}

export interface SimulationDetail {
  algorithm_used: string | null
  bess_factor: number
  completed_at: string | null
  created_at: string
  dispatch: Record<string, unknown>[] | null
  error_message: string | null
  forecast_data: Record<string, unknown> | null
  horizon_hours: number
  id: number
  kpis: Record<string, unknown> | null
  power_contract_kw: number | null
  pv_factor: number
  sim_year: number | null
  solve_time_s: number | null
  started_at: string | null
  status: SimulationStatus
  strategy_id: number
}

export interface SimulationResponse {
  algorithm_used: string | null
  bess_factor: number
  completed_at: string | null
  created_at: string
  error_message: string | null
  horizon_hours: number
  id: number
  kpis: Record<string, unknown> | null
  power_contract_kw: number | null
  pv_factor: number
  sim_year: number | null
  solve_time_s: number | null
  started_at: string | null
  status: SimulationStatus
  strategy_id: number
}

export type SimulationStatus = 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'

export interface SimulationStatusResponse {
  error_message: string | null
  id: number
  solve_time_s: number | null
  status: SimulationStatus
}

export interface SizingRecommendation {
  asset_type: AssetType
  rationale: string
  recommended_capacity_kw: number
  unit: string
}

export interface SizingResponse {
  environment_id: number
  recommendations: SizingRecommendation[]
}

export interface TriggerExplanationRequest {
  force?: boolean
}

export interface ValidationError {
  ctx?: Record<string, unknown>
  input?: unknown
  loc: Array<string | number>
  msg: string
  type: string
}

export interface WorkspaceCreate {
  description?: string | null
  name: string
  slug?: string | null
}

export interface WorkspaceInviteCreate {
  email: string
  role?: WorkspaceRole
}

export interface WorkspaceInviteRead {
  created_at: string
  email: string
  expires_at: string
  id: number
  role: WorkspaceRole
  status: InviteStatus
  workspace_id: number
}

export interface WorkspaceMemberRead {
  id: number
  joined_at: string
  role: WorkspaceRole
  user_email?: string | null
  user_id: number
  user_name?: string | null
  workspace_id: number
}

export interface WorkspaceMemberUpdate {
  role: WorkspaceRole
}

export interface WorkspaceRead {
  created_at: string
  description: string | null
  id: number
  member_count?: number | null
  name: string
  owner_id: number
  slug: string
  updated_at: string
}

export type WorkspaceRole = 'OWNER' | 'ADMIN' | 'MEMBER' | 'VIEWER'

export interface WorkspaceUpdate {
  description?: string | null
  name?: string | null
}

export interface app__schemas__compliance__ExtractedRule {
  confidence?: number
  if: string
  then: string
}

export interface app__services__rule_extraction_service__ExtractedRule {
  action: string
  condition: string
  confidence: number
  samples?: number
}

// ─── Operations ─────────────────────────────────────────────────────────────

export interface ApiOperations {
  check_dataset_quality_api_v1_datasets__dataset_id__quality_post: {
    path: '/api/v1/datasets/{dataset_id}/quality'
    method: 'post'
    parameters: {
      path: {
        dataset_id: number
      }
      query: never
      header: never
    }
    requestBody: DatasetQualityCheckRequest | null | undefined
    responses: {
      200: DatasetQualityRead
      422: HTTPValidationError
    }
  }
  clone_experiment_endpoint_api_v1_experiments__experiment_id__clone_post: {
    path: '/api/v1/experiments/{experiment_id}/clone'
    method: 'post'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      201: ExperimentOut
      422: HTTPValidationError
    }
  }
  compare_algorithms_endpoint_api_v1_simulations__simulation_id__compare_post: {
    path: '/api/v1/simulations/{simulation_id}/compare'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: SimulationComparisonRequest
    responses: {
      201: SimulationComparisonResponse
      422: HTTPValidationError
    }
  }
  compare_scenarios_api_v1_environments__eid__scenarios_compare_get: {
    path: '/api/v1/environments/{eid}/scenarios/compare'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: {
        ids: string
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ScenarioCompareResponse
      422: HTTPValidationError
    }
  }
  copy_environment_endpoint_api_v1_environments__environment_id__copy_post: {
    path: '/api/v1/environments/{environment_id}/copy'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: EnvironmentCopy
    responses: {
      201: EnvironmentResponse
      422: HTTPValidationError
    }
  }
  crawl_forecast_data_api_v1_forecast_tasks__task_id__forecast_data_crawl_post: {
    path: '/api/v1/forecast-tasks/{task_id}/forecast-data/crawl'
    method: 'post'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: ForecastCrawlRequest
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  crawl_historical_data_api_v1_forecast_tasks__task_id__historical_data_crawl_post: {
    path: '/api/v1/forecast-tasks/{task_id}/historical-data/crawl'
    method: 'post'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: HistoricalCrawlRequest
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  create_asset_endpoint_api_v1_environments__eid__assets_post: {
    path: '/api/v1/environments/{eid}/assets'
    method: 'post'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: AssetCreate
    responses: {
      201: AssetResponse
      422: HTTPValidationError
    }
  }
  create_building_endpoint_api_v1_environments__eid__buildings_post: {
    path: '/api/v1/environments/{eid}/buildings'
    method: 'post'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: BuildingCreate
    responses: {
      201: BuildingResponse
      422: HTTPValidationError
    }
  }
  create_counterfactual_api_v1_experiments__experiment_id__counterfactual_proposals_post: {
    path: '/api/v1/experiments/{experiment_id}/counterfactual-proposals'
    method: 'post'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: CounterfactualProposalCreate
    responses: {
      201: CounterfactualProposalResponse
      422: HTTPValidationError
    }
  }
  create_environment_endpoint_api_v1_environments_post: {
    path: '/api/v1/environments'
    method: 'post'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: EnvironmentCreate
    responses: {
      201: EnvironmentResponse
      422: HTTPValidationError
    }
  }
  create_environment_run_endpoint_api_v1_environments__environment_id__runs_post: {
    path: '/api/v1/environments/{environment_id}/runs'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: EnvironmentRunCreate
    responses: {
      201: EnvironmentRunResponse
      422: HTTPValidationError
    }
  }
  create_environment_simulation_api_v1_environments__environment_id__simulations_post: {
    path: '/api/v1/environments/{environment_id}/simulations'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: EnvironmentSimulationCreate
    responses: {
      201: SimulationResponse
      422: HTTPValidationError
    }
  }
  create_experiment_endpoint_api_v1_experiments_post: {
    path: '/api/v1/experiments'
    method: 'post'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: ExperimentCreate
    responses: {
      201: ExperimentOut
      422: HTTPValidationError
    }
  }
  create_forecast_task_api_v1_forecast_tasks_post: {
    path: '/api/v1/forecast-tasks'
    method: 'post'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: ForecastTaskCreate
    responses: {
      201: ForecastTaskResponse
      422: HTTPValidationError
    }
  }
  create_lec_endpoint_api_v1_environments__eid__lecs_post: {
    path: '/api/v1/environments/{eid}/lecs'
    method: 'post'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: LECCreate
    responses: {
      201: LECResponse
      422: HTTPValidationError
    }
  }
  create_scenario_api_v1_environments__eid__scenarios_post: {
    path: '/api/v1/environments/{eid}/scenarios'
    method: 'post'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: ScenarioCreate
    responses: {
      201: ScenarioResponse
      422: HTTPValidationError
    }
  }
  create_workspace_api_v1_workspaces_post: {
    path: '/api/v1/workspaces'
    method: 'post'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: WorkspaceCreate
    responses: {
      201: WorkspaceRead
      422: HTTPValidationError
    }
  }
  delete_comparison_endpoint_api_v1_comparisons__comparison_id__delete: {
    path: '/api/v1/comparisons/{comparison_id}'
    method: 'delete'
    parameters: {
      path: {
        comparison_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_dataset_api_v1_datasets__dataset_id__delete: {
    path: '/api/v1/datasets/{dataset_id}'
    method: 'delete'
    parameters: {
      path: {
        dataset_id: number
      }
      query: {
        force?: boolean
      }
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_environment_endpoint_api_v1_environments__environment_id__delete: {
    path: '/api/v1/environments/{environment_id}'
    method: 'delete'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_experiment_endpoint_api_v1_experiments__experiment_id__delete: {
    path: '/api/v1/experiments/{experiment_id}'
    method: 'delete'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_forecast_task_api_v1_forecast_tasks__task_id__delete: {
    path: '/api/v1/forecast-tasks/{task_id}'
    method: 'delete'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_forecast_task_schedule_api_v1_forecast_tasks__task_id__schedule_delete: {
    path: '/api/v1/forecast-tasks/{task_id}/schedule'
    method: 'delete'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_simulation_endpoint_api_v1_simulations__simulation_id__delete: {
    path: '/api/v1/simulations/{simulation_id}'
    method: 'delete'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  delete_workspace_api_v1_workspaces__workspace_id__delete: {
    path: '/api/v1/workspaces/{workspace_id}'
    method: 'delete'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  download_dataset_api_v1_datasets__dataset_id__download_get: {
    path: '/api/v1/datasets/{dataset_id}/download'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  explain_hour_api_v1_simulations__simulation_id__explain__hour__get: {
    path: '/api/v1/simulations/{simulation_id}/explain/{hour}'
    method: 'get'
    parameters: {
      path: {
        hour: number
        simulation_id: number
      }
      query: {
        level?: string
      }
      header: never
    }
    requestBody: never
    responses: {
      200: HourlyExplanationResponse
      422: HTTPValidationError
    }
  }
  export_assets_api_v1_environments__eid__export_assets_csv_get: {
    path: '/api/v1/environments/{eid}/export/assets.csv'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  export_buildings_api_v1_environments__eid__export_buildings_csv_get: {
    path: '/api/v1/environments/{eid}/export/buildings.csv'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  export_environment_run_api_v1_environments__environment_id__runs__run_id__export_get: {
    path: '/api/v1/environments/{environment_id}/runs/{run_id}/export'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
        run_id: number
      }
      query: {
        format?: string
      }
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  export_experiment_results_endpoint_api_v1_experiments__experiment_id__export_get: {
    path: '/api/v1/experiments/{experiment_id}/export'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: {
        format?: string
      }
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  extract_rules_api_v1_simulations__simulation_id__extract_rules_post: {
    path: '/api/v1/simulations/{simulation_id}/extract-rules'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: RuleExtractionResponse
      422: HTTPValidationError
    }
  }
  generate_counterfactual_api_v1_simulations__simulation_id__counterfactuals_post: {
    path: '/api/v1/simulations/{simulation_id}/counterfactuals'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: CounterfactualRequest
    responses: {
      201: CounterfactualResponse
      422: HTTPValidationError
    }
  }
  get_algorithm_recommendation_api_v1_environments__environment_id__recommendation_get: {
    path: '/api/v1/environments/{environment_id}/recommendation'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: {
        horizon_hours?: number
        speed_preference?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ScenarioRecommendationResponse
      422: HTTPValidationError
    }
  }
  get_comparison_dispatch_endpoint_api_v1_comparisons__comparison_id__dispatch_get: {
    path: '/api/v1/comparisons/{comparison_id}/dispatch'
    method: 'get'
    parameters: {
      path: {
        comparison_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: AlgorithmComparisonDispatchResponse
      422: HTTPValidationError
    }
  }
  get_comparison_endpoint_api_v1_comparisons__comparison_id__get: {
    path: '/api/v1/comparisons/{comparison_id}'
    method: 'get'
    parameters: {
      path: {
        comparison_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: AlgorithmComparisonResponse
      422: HTTPValidationError
    }
  }
  get_comparison_endpoint_api_v1_simulations__simulation_id__compare_get: {
    path: '/api/v1/simulations/{simulation_id}/compare'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SimulationComparisonResponse
      422: HTTPValidationError
    }
  }
  get_compliance_checklist_api_v1_simulations__simulation_id__compliance_checklist_get: {
    path: '/api/v1/simulations/{simulation_id}/compliance-checklist'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ComplianceChecklistResponse
      422: HTTPValidationError
    }
  }
  get_compliance_report_api_v1_simulations__simulation_id__compliance_report_get: {
    path: '/api/v1/simulations/{simulation_id}/compliance-report'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: {
        include_override_history?: boolean
        include_rules?: boolean
        include_shap?: boolean
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ComplianceReportResponse
      422: HTTPValidationError
    }
  }
  get_dataset_api_v1_datasets__dataset_id__get: {
    path: '/api/v1/datasets/{dataset_id}'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetResponse
      422: HTTPValidationError
    }
  }
  get_dataset_quality_api_v1_datasets__dataset_id__quality_get: {
    path: '/api/v1/datasets/{dataset_id}/quality'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetQualityRead
      422: HTTPValidationError
    }
  }
  get_environment_endpoint_api_v1_environments__environment_id__get: {
    path: '/api/v1/environments/{environment_id}'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentDetailResponse
      422: HTTPValidationError
    }
  }
  get_environment_run_battery_flows_api_v1_environments__environment_id__runs__run_id__battery_flows_get: {
    path: '/api/v1/environments/{environment_id}/runs/{run_id}/battery-flows'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
        run_id: number
      }
      query: {
        simulation_id: string
      }
      header: never
    }
    requestBody: never
    responses: {
      200: BatteryFlowsResponse
      422: HTTPValidationError
    }
  }
  get_environment_run_endpoint_api_v1_environments__environment_id__runs__run_id__get: {
    path: '/api/v1/environments/{environment_id}/runs/{run_id}'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
        run_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentRunResponse
      422: HTTPValidationError
    }
  }
  get_environment_weather_api_v1_environments__environment_id__weather_get: {
    path: '/api/v1/environments/{environment_id}/weather'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  get_experiment_accuracy_endpoint_api_v1_experiments__experiment_id__accuracy_get: {
    path: '/api/v1/experiments/{experiment_id}/accuracy'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: {
        days?: number
        model_id?: string | null
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastAccuracyPoint[]
      422: HTTPValidationError
    }
  }
  get_experiment_drift_api_v1_experiments__experiment_id__drift_get: {
    path: '/api/v1/experiments/{experiment_id}/drift'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  get_experiment_endpoint_api_v1_experiments__experiment_id__get: {
    path: '/api/v1/experiments/{experiment_id}'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ExperimentOut
      422: HTTPValidationError
    }
  }
  get_experiment_results_endpoint_api_v1_experiments__experiment_id__results_get: {
    path: '/api/v1/experiments/{experiment_id}/results'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  get_extracted_rules_api_v1_simulations__simulation_id__extracted_rules_get: {
    path: '/api/v1/simulations/{simulation_id}/extracted-rules'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: RuleExtractionResponse
      422: HTTPValidationError
    }
  }
  get_forecast_series_api_v1_forecast_tasks__task_id__series_get: {
    path: '/api/v1/forecast-tasks/{task_id}/series'
    method: 'get'
    parameters: {
      path: {
        task_id: number
      }
      query: {
        date?: string | null
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastSeriesResponse
      422: HTTPValidationError
    }
  }
  get_forecast_task_api_v1_forecast_tasks__task_id__get: {
    path: '/api/v1/forecast-tasks/{task_id}'
    method: 'get'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastTaskResponse
      422: HTTPValidationError
    }
  }
  get_model_catalog_api_v1_forecast_tasks_model_catalog_get: {
    path: '/api/v1/forecast-tasks/model-catalog'
    method: 'get'
    parameters: {
      path: never
      query: {
        forecast_type?: 'electric_demand' | 'pv_generation' | 'market_price' | 'heat_demand'
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastModelCatalogResponse
      422: HTTPValidationError
    }
  }
  get_model_comparison_api_v1_experiments_models_comparison_get: {
    path: '/api/v1/experiments/models/comparison'
    method: 'get'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ModelComparisonResponse
    }
  }
  get_shap_explanation_api_v1_simulations__simulation_id__explanations_get: {
    path: '/api/v1/simulations/{simulation_id}/explanations'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ShapExplanationResponse
      422: HTTPValidationError
    }
  }
  get_shap_summary_api_v1_simulations__simulation_id__explanations_summary_get: {
    path: '/api/v1/simulations/{simulation_id}/explanations/summary'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ShapSummaryResponse
      422: HTTPValidationError
    }
  }
  get_simulation_detail_api_v1_simulations__simulation_id__detail_get: {
    path: '/api/v1/simulations/{simulation_id}/detail'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SimulationDetail
      422: HTTPValidationError
    }
  }
  get_simulation_endpoint_api_v1_simulations__simulation_id__get: {
    path: '/api/v1/simulations/{simulation_id}'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SimulationResponse
      422: HTTPValidationError
    }
  }
  get_simulation_status_api_v1_simulations__simulation_id__status_get: {
    path: '/api/v1/simulations/{simulation_id}/status'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SimulationStatusResponse
      422: HTTPValidationError
    }
  }
  get_workspace_api_v1_workspaces__workspace_id__get: {
    path: '/api/v1/workspaces/{workspace_id}'
    method: 'get'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: WorkspaceRead
      422: HTTPValidationError
    }
  }
  inspect_dataset_api_v1_datasets__dataset_id__inspect_get: {
    path: '/api/v1/datasets/{dataset_id}/inspect'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: {
        rows?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetInspectRead
      422: HTTPValidationError
    }
  }
  list_assets_api_v1_environments__eid__assets_get: {
    path: '/api/v1/environments/{eid}/assets'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: AssetResponse[]
      422: HTTPValidationError
    }
  }
  list_buildings_api_v1_environments__eid__buildings_get: {
    path: '/api/v1/environments/{eid}/buildings'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: BuildingResponse[]
      422: HTTPValidationError
    }
  }
  list_counterfactuals_api_v1_simulations__simulation_id__counterfactuals_get: {
    path: '/api/v1/simulations/{simulation_id}/counterfactuals'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: CounterfactualResponse[]
      422: HTTPValidationError
    }
  }
  list_dataset_versions_api_v1_datasets__dataset_id__versions_get: {
    path: '/api/v1/datasets/{dataset_id}/versions'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetVersionRead[]
      422: HTTPValidationError
    }
  }
  list_datasets_api_v1_datasets_get: {
    path: '/api/v1/datasets'
    method: 'get'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetResponse[]
    }
  }
  list_environment_files_api_v1_environments__environment_id__files_get: {
    path: '/api/v1/environments/{environment_id}/files'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentFileListResponse
      422: HTTPValidationError
    }
  }
  list_environment_runs_endpoint_api_v1_environments__environment_id__runs_get: {
    path: '/api/v1/environments/{environment_id}/runs'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentRunResponse[]
      422: HTTPValidationError
    }
  }
  list_environment_simulations_api_v1_environments__environment_id__simulations_get: {
    path: '/api/v1/environments/{environment_id}/simulations'
    method: 'get'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentSimulationResponse[]
      422: HTTPValidationError
    }
  }
  list_environments_api_v1_environments_get: {
    path: '/api/v1/environments'
    method: 'get'
    parameters: {
      path: never
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: EnvironmentListItem[]
      422: HTTPValidationError
    }
  }
  list_experiments_endpoint_api_v1_experiments_get: {
    path: '/api/v1/experiments'
    method: 'get'
    parameters: {
      path: never
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ExperimentSummaryOut[]
      422: HTTPValidationError
    }
  }
  list_explanations_api_v1_experiments__experiment_id__explanations_get: {
    path: '/api/v1/experiments/{experiment_id}/explanations'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: ArtifactResponse[]
      422: HTTPValidationError
    }
  }
  list_forecast_task_runs_api_v1_forecast_tasks__task_id__runs_get: {
    path: '/api/v1/forecast-tasks/{task_id}/runs'
    method: 'get'
    parameters: {
      path: {
        task_id: number
      }
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastRunSummary[]
      422: HTTPValidationError
    }
  }
  list_forecast_tasks_api_v1_forecast_tasks_get: {
    path: '/api/v1/forecast-tasks'
    method: 'get'
    parameters: {
      path: never
      query: {
        limit?: number
        skip?: number
        workspace_id?: number | null
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ForecastTaskResponse[]
      422: HTTPValidationError
    }
  }
  list_invites_api_v1_workspaces__workspace_id__invites_get: {
    path: '/api/v1/workspaces/{workspace_id}/invites'
    method: 'get'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: WorkspaceInviteRead[]
      422: HTTPValidationError
    }
  }
  list_lecs_api_v1_environments__eid__lecs_get: {
    path: '/api/v1/environments/{eid}/lecs'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: LECResponse[]
      422: HTTPValidationError
    }
  }
  list_members_api_v1_workspaces__workspace_id__members_get: {
    path: '/api/v1/workspaces/{workspace_id}/members'
    method: 'get'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: WorkspaceMemberRead[]
      422: HTTPValidationError
    }
  }
  list_scenarios_api_v1_environments__eid__scenarios_get: {
    path: '/api/v1/environments/{eid}/scenarios'
    method: 'get'
    parameters: {
      path: {
        eid: number
      }
      query: {
        limit?: number
        skip?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: ScenarioResponse[]
      422: HTTPValidationError
    }
  }
  list_workspaces_api_v1_workspaces_get: {
    path: '/api/v1/workspaces'
    method: 'get'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: WorkspaceRead[]
    }
  }
  override_ai_decision_api_v1_simulations__simulation_id__decisions_override_post: {
    path: '/api/v1/simulations/{simulation_id}/decisions/override'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: AIDecisionOverrideRequest
    responses: {
      201: AIDecisionResponse
      422: HTTPValidationError
    }
  }
  preview_dataset_api_v1_datasets__dataset_id__preview_get: {
    path: '/api/v1/datasets/{dataset_id}/preview'
    method: 'get'
    parameters: {
      path: {
        dataset_id: number
      }
      query: {
        rows?: number
      }
      header: never
    }
    requestBody: never
    responses: {
      200: DatasetPreviewResponse
      422: HTTPValidationError
    }
  }
  profile_forecast_task_api_v1_forecast_tasks__task_id__profile_post: {
    path: '/api/v1/forecast-tasks/{task_id}/profile'
    method: 'post'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: ProfileRequest
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  recommend_sizing_api_v1_environments__environment_id__sizing_recommend_post: {
    path: '/api/v1/environments/{environment_id}/sizing/recommend'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SizingResponse
      422: HTTPValidationError
    }
  }
  remove_member_api_v1_workspaces__workspace_id__members__user_id__delete: {
    path: '/api/v1/workspaces/{workspace_id}/members/{user_id}'
    method: 'delete'
    parameters: {
      path: {
        user_id: number
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  rename_experiment_endpoint_api_v1_experiments__experiment_id__patch: {
    path: '/api/v1/experiments/{experiment_id}'
    method: 'patch'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: ExperimentRename
    responses: {
      200: ExperimentOut
      422: HTTPValidationError
    }
  }
  rerun_simulation_api_v1_simulations__simulation_id__rerun_post: {
    path: '/api/v1/simulations/{simulation_id}/rerun'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: SimulationResponse
      422: HTTPValidationError
    }
  }
  resend_invite_api_v1_workspaces__workspace_id__invites__invite_id__resend_post: {
    path: '/api/v1/workspaces/{workspace_id}/invites/{invite_id}/resend'
    method: 'post'
    parameters: {
      path: {
        invite_id: number
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: WorkspaceInviteRead
      422: HTTPValidationError
    }
  }
  revoke_invite_api_v1_workspaces__workspace_id__invites__invite_id__delete: {
    path: '/api/v1/workspaces/{workspace_id}/invites/{invite_id}'
    method: 'delete'
    parameters: {
      path: {
        invite_id: number
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      204: void
      422: HTTPValidationError
    }
  }
  run_forecast_task_api_v1_forecast_tasks__task_id__run_post: {
    path: '/api/v1/forecast-tasks/{task_id}/run'
    method: 'post'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  schedule_forecast_task_api_v1_forecast_tasks__task_id__schedule_put: {
    path: '/api/v1/forecast-tasks/{task_id}/schedule'
    method: 'put'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: ScheduleRequest
    responses: {
      200: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  send_invite_api_v1_workspaces__workspace_id__invites_post: {
    path: '/api/v1/workspaces/{workspace_id}/invites'
    method: 'post'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: WorkspaceInviteCreate
    responses: {
      201: WorkspaceInviteRead
      422: HTTPValidationError
    }
  }
  stream_experiment_progress_api_v1_experiments__experiment_id__stream_get: {
    path: '/api/v1/experiments/{experiment_id}/stream'
    method: 'get'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  stream_simulation_progress_api_v1_simulations__simulation_id__stream_get: {
    path: '/api/v1/simulations/{simulation_id}/stream'
    method: 'get'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: never
    responses: {
      200: unknown
      422: HTTPValidationError
    }
  }
  trigger_explanation_api_v1_experiments__experiment_id__explanations_post: {
    path: '/api/v1/experiments/{experiment_id}/explanations'
    method: 'post'
    parameters: {
      path: {
        experiment_id: number
      }
      query: never
      header: never
    }
    requestBody: TriggerExplanationRequest | null | undefined
    responses: {
      201: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  trigger_shap_computation_api_v1_simulations__simulation_id__explanations_post: {
    path: '/api/v1/simulations/{simulation_id}/explanations'
    method: 'post'
    parameters: {
      path: {
        simulation_id: number
      }
      query: never
      header: never
    }
    requestBody: ShapExplanationRequest
    responses: {
      201: Record<string, unknown>
      422: HTTPValidationError
    }
  }
  update_environment_endpoint_api_v1_environments__environment_id__patch: {
    path: '/api/v1/environments/{environment_id}'
    method: 'patch'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: EnvironmentUpdate
    responses: {
      200: EnvironmentResponse
      422: HTTPValidationError
    }
  }
  update_forecast_task_api_v1_forecast_tasks__task_id__patch: {
    path: '/api/v1/forecast-tasks/{task_id}'
    method: 'patch'
    parameters: {
      path: {
        task_id: number
      }
      query: never
      header: never
    }
    requestBody: ForecastTaskUpdate
    responses: {
      200: ForecastTaskResponse
      422: HTTPValidationError
    }
  }
  update_member_role_api_v1_workspaces__workspace_id__members__user_id__patch: {
    path: '/api/v1/workspaces/{workspace_id}/members/{user_id}'
    method: 'patch'
    parameters: {
      path: {
        user_id: number
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: WorkspaceMemberUpdate
    responses: {
      200: WorkspaceMemberRead
      422: HTTPValidationError
    }
  }
  update_workspace_api_v1_workspaces__workspace_id__patch: {
    path: '/api/v1/workspaces/{workspace_id}'
    method: 'patch'
    parameters: {
      path: {
        workspace_id: number
      }
      query: never
      header: never
    }
    requestBody: WorkspaceUpdate
    responses: {
      200: WorkspaceRead
      422: HTTPValidationError
    }
  }
  upload_dataset_api_v1_datasets_post: {
    path: '/api/v1/datasets'
    method: 'post'
    parameters: {
      path: never
      query: never
      header: never
    }
    requestBody: Body_upload_dataset_api_v1_datasets_post
    responses: {
      201: DatasetResponse
      422: HTTPValidationError
    }
  }
  upload_environment_building_parameters_file_api_v1_environments__environment_id__files_building_parameters_post: {
    path: '/api/v1/environments/{environment_id}/files/building-parameters'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: Body_upload_environment_building_parameters_file_api_v1_environments__environment_id__files_building_parameters_post
    responses: {
      200: EnvironmentFileUploadResponse
      422: HTTPValidationError
    }
  }
  upload_environment_demand_file_api_v1_environments__environment_id__files_demand_post: {
    path: '/api/v1/environments/{environment_id}/files/demand'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: Body_upload_environment_demand_file_api_v1_environments__environment_id__files_demand_post
    responses: {
      200: EnvironmentFileUploadResponse
      422: HTTPValidationError
    }
  }
  upload_environment_pv_file_api_v1_environments__environment_id__files_pv_post: {
    path: '/api/v1/environments/{environment_id}/files/pv'
    method: 'post'
    parameters: {
      path: {
        environment_id: number
      }
      query: never
      header: never
    }
    requestBody: Body_upload_environment_pv_file_api_v1_environments__environment_id__files_pv_post
    responses: {
      200: EnvironmentFileUploadResponse
      422: HTTPValidationError
    }
  }
}

// ─── Paths ──────────────────────────────────────────────────────────────────

export interface ApiPaths {
  '/api/v1/comparisons/{comparison_id}': {
    get: ApiOperations['get_comparison_endpoint_api_v1_comparisons__comparison_id__get']
    delete: ApiOperations['delete_comparison_endpoint_api_v1_comparisons__comparison_id__delete']
  }
  '/api/v1/comparisons/{comparison_id}/dispatch': {
    get: ApiOperations['get_comparison_dispatch_endpoint_api_v1_comparisons__comparison_id__dispatch_get']
  }
  '/api/v1/datasets': {
    get: ApiOperations['list_datasets_api_v1_datasets_get']
    post: ApiOperations['upload_dataset_api_v1_datasets_post']
  }
  '/api/v1/datasets/{dataset_id}': {
    get: ApiOperations['get_dataset_api_v1_datasets__dataset_id__get']
    delete: ApiOperations['delete_dataset_api_v1_datasets__dataset_id__delete']
  }
  '/api/v1/datasets/{dataset_id}/download': {
    get: ApiOperations['download_dataset_api_v1_datasets__dataset_id__download_get']
  }
  '/api/v1/datasets/{dataset_id}/inspect': {
    get: ApiOperations['inspect_dataset_api_v1_datasets__dataset_id__inspect_get']
  }
  '/api/v1/datasets/{dataset_id}/preview': {
    get: ApiOperations['preview_dataset_api_v1_datasets__dataset_id__preview_get']
  }
  '/api/v1/datasets/{dataset_id}/quality': {
    get: ApiOperations['get_dataset_quality_api_v1_datasets__dataset_id__quality_get']
    post: ApiOperations['check_dataset_quality_api_v1_datasets__dataset_id__quality_post']
  }
  '/api/v1/datasets/{dataset_id}/versions': {
    get: ApiOperations['list_dataset_versions_api_v1_datasets__dataset_id__versions_get']
  }
  '/api/v1/environments': {
    get: ApiOperations['list_environments_api_v1_environments_get']
    post: ApiOperations['create_environment_endpoint_api_v1_environments_post']
  }
  '/api/v1/environments/{eid}/assets': {
    get: ApiOperations['list_assets_api_v1_environments__eid__assets_get']
    post: ApiOperations['create_asset_endpoint_api_v1_environments__eid__assets_post']
  }
  '/api/v1/environments/{eid}/buildings': {
    get: ApiOperations['list_buildings_api_v1_environments__eid__buildings_get']
    post: ApiOperations['create_building_endpoint_api_v1_environments__eid__buildings_post']
  }
  '/api/v1/environments/{eid}/export/assets.csv': {
    get: ApiOperations['export_assets_api_v1_environments__eid__export_assets_csv_get']
  }
  '/api/v1/environments/{eid}/export/buildings.csv': {
    get: ApiOperations['export_buildings_api_v1_environments__eid__export_buildings_csv_get']
  }
  '/api/v1/environments/{eid}/lecs': {
    get: ApiOperations['list_lecs_api_v1_environments__eid__lecs_get']
    post: ApiOperations['create_lec_endpoint_api_v1_environments__eid__lecs_post']
  }
  '/api/v1/environments/{eid}/scenarios': {
    get: ApiOperations['list_scenarios_api_v1_environments__eid__scenarios_get']
    post: ApiOperations['create_scenario_api_v1_environments__eid__scenarios_post']
  }
  '/api/v1/environments/{eid}/scenarios/compare': {
    get: ApiOperations['compare_scenarios_api_v1_environments__eid__scenarios_compare_get']
  }
  '/api/v1/environments/{environment_id}': {
    get: ApiOperations['get_environment_endpoint_api_v1_environments__environment_id__get']
    patch: ApiOperations['update_environment_endpoint_api_v1_environments__environment_id__patch']
    delete: ApiOperations['delete_environment_endpoint_api_v1_environments__environment_id__delete']
  }
  '/api/v1/environments/{environment_id}/copy': {
    post: ApiOperations['copy_environment_endpoint_api_v1_environments__environment_id__copy_post']
  }
  '/api/v1/environments/{environment_id}/files': {
    get: ApiOperations['list_environment_files_api_v1_environments__environment_id__files_get']
  }
  '/api/v1/environments/{environment_id}/files/building-parameters': {
    post: ApiOperations['upload_environment_building_parameters_file_api_v1_environments__environment_id__files_building_parameters_post']
  }
  '/api/v1/environments/{environment_id}/files/demand': {
    post: ApiOperations['upload_environment_demand_file_api_v1_environments__environment_id__files_demand_post']
  }
  '/api/v1/environments/{environment_id}/files/pv': {
    post: ApiOperations['upload_environment_pv_file_api_v1_environments__environment_id__files_pv_post']
  }
  '/api/v1/environments/{environment_id}/recommendation': {
    get: ApiOperations['get_algorithm_recommendation_api_v1_environments__environment_id__recommendation_get']
  }
  '/api/v1/environments/{environment_id}/runs': {
    get: ApiOperations['list_environment_runs_endpoint_api_v1_environments__environment_id__runs_get']
    post: ApiOperations['create_environment_run_endpoint_api_v1_environments__environment_id__runs_post']
  }
  '/api/v1/environments/{environment_id}/runs/{run_id}': {
    get: ApiOperations['get_environment_run_endpoint_api_v1_environments__environment_id__runs__run_id__get']
  }
  '/api/v1/environments/{environment_id}/runs/{run_id}/battery-flows': {
    get: ApiOperations['get_environment_run_battery_flows_api_v1_environments__environment_id__runs__run_id__battery_flows_get']
  }
  '/api/v1/environments/{environment_id}/runs/{run_id}/export': {
    get: ApiOperations['export_environment_run_api_v1_environments__environment_id__runs__run_id__export_get']
  }
  '/api/v1/environments/{environment_id}/simulations': {
    get: ApiOperations['list_environment_simulations_api_v1_environments__environment_id__simulations_get']
    post: ApiOperations['create_environment_simulation_api_v1_environments__environment_id__simulations_post']
  }
  '/api/v1/environments/{environment_id}/sizing/recommend': {
    post: ApiOperations['recommend_sizing_api_v1_environments__environment_id__sizing_recommend_post']
  }
  '/api/v1/environments/{environment_id}/weather': {
    get: ApiOperations['get_environment_weather_api_v1_environments__environment_id__weather_get']
  }
  '/api/v1/experiments': {
    get: ApiOperations['list_experiments_endpoint_api_v1_experiments_get']
    post: ApiOperations['create_experiment_endpoint_api_v1_experiments_post']
  }
  '/api/v1/experiments/models/comparison': {
    get: ApiOperations['get_model_comparison_api_v1_experiments_models_comparison_get']
  }
  '/api/v1/experiments/{experiment_id}': {
    get: ApiOperations['get_experiment_endpoint_api_v1_experiments__experiment_id__get']
    patch: ApiOperations['rename_experiment_endpoint_api_v1_experiments__experiment_id__patch']
    delete: ApiOperations['delete_experiment_endpoint_api_v1_experiments__experiment_id__delete']
  }
  '/api/v1/experiments/{experiment_id}/accuracy': {
    get: ApiOperations['get_experiment_accuracy_endpoint_api_v1_experiments__experiment_id__accuracy_get']
  }
  '/api/v1/experiments/{experiment_id}/clone': {
    post: ApiOperations['clone_experiment_endpoint_api_v1_experiments__experiment_id__clone_post']
  }
  '/api/v1/experiments/{experiment_id}/counterfactual-proposals': {
    post: ApiOperations['create_counterfactual_api_v1_experiments__experiment_id__counterfactual_proposals_post']
  }
  '/api/v1/experiments/{experiment_id}/drift': {
    get: ApiOperations['get_experiment_drift_api_v1_experiments__experiment_id__drift_get']
  }
  '/api/v1/experiments/{experiment_id}/explanations': {
    get: ApiOperations['list_explanations_api_v1_experiments__experiment_id__explanations_get']
    post: ApiOperations['trigger_explanation_api_v1_experiments__experiment_id__explanations_post']
  }
  '/api/v1/experiments/{experiment_id}/export': {
    get: ApiOperations['export_experiment_results_endpoint_api_v1_experiments__experiment_id__export_get']
  }
  '/api/v1/experiments/{experiment_id}/results': {
    get: ApiOperations['get_experiment_results_endpoint_api_v1_experiments__experiment_id__results_get']
  }
  '/api/v1/experiments/{experiment_id}/stream': {
    get: ApiOperations['stream_experiment_progress_api_v1_experiments__experiment_id__stream_get']
  }
  '/api/v1/forecast-tasks': {
    get: ApiOperations['list_forecast_tasks_api_v1_forecast_tasks_get']
    post: ApiOperations['create_forecast_task_api_v1_forecast_tasks_post']
  }
  '/api/v1/forecast-tasks/model-catalog': {
    get: ApiOperations['get_model_catalog_api_v1_forecast_tasks_model_catalog_get']
  }
  '/api/v1/forecast-tasks/{task_id}': {
    get: ApiOperations['get_forecast_task_api_v1_forecast_tasks__task_id__get']
    patch: ApiOperations['update_forecast_task_api_v1_forecast_tasks__task_id__patch']
    delete: ApiOperations['delete_forecast_task_api_v1_forecast_tasks__task_id__delete']
  }
  '/api/v1/forecast-tasks/{task_id}/forecast-data/crawl': {
    post: ApiOperations['crawl_forecast_data_api_v1_forecast_tasks__task_id__forecast_data_crawl_post']
  }
  '/api/v1/forecast-tasks/{task_id}/historical-data/crawl': {
    post: ApiOperations['crawl_historical_data_api_v1_forecast_tasks__task_id__historical_data_crawl_post']
  }
  '/api/v1/forecast-tasks/{task_id}/profile': {
    post: ApiOperations['profile_forecast_task_api_v1_forecast_tasks__task_id__profile_post']
  }
  '/api/v1/forecast-tasks/{task_id}/run': {
    post: ApiOperations['run_forecast_task_api_v1_forecast_tasks__task_id__run_post']
  }
  '/api/v1/forecast-tasks/{task_id}/runs': {
    get: ApiOperations['list_forecast_task_runs_api_v1_forecast_tasks__task_id__runs_get']
  }
  '/api/v1/forecast-tasks/{task_id}/schedule': {
    put: ApiOperations['schedule_forecast_task_api_v1_forecast_tasks__task_id__schedule_put']
    delete: ApiOperations['delete_forecast_task_schedule_api_v1_forecast_tasks__task_id__schedule_delete']
  }
  '/api/v1/forecast-tasks/{task_id}/series': {
    get: ApiOperations['get_forecast_series_api_v1_forecast_tasks__task_id__series_get']
  }
  '/api/v1/simulations/{simulation_id}': {
    get: ApiOperations['get_simulation_endpoint_api_v1_simulations__simulation_id__get']
    delete: ApiOperations['delete_simulation_endpoint_api_v1_simulations__simulation_id__delete']
  }
  '/api/v1/simulations/{simulation_id}/compare': {
    get: ApiOperations['get_comparison_endpoint_api_v1_simulations__simulation_id__compare_get']
    post: ApiOperations['compare_algorithms_endpoint_api_v1_simulations__simulation_id__compare_post']
  }
  '/api/v1/simulations/{simulation_id}/compliance-checklist': {
    get: ApiOperations['get_compliance_checklist_api_v1_simulations__simulation_id__compliance_checklist_get']
  }
  '/api/v1/simulations/{simulation_id}/compliance-report': {
    get: ApiOperations['get_compliance_report_api_v1_simulations__simulation_id__compliance_report_get']
  }
  '/api/v1/simulations/{simulation_id}/counterfactuals': {
    get: ApiOperations['list_counterfactuals_api_v1_simulations__simulation_id__counterfactuals_get']
    post: ApiOperations['generate_counterfactual_api_v1_simulations__simulation_id__counterfactuals_post']
  }
  '/api/v1/simulations/{simulation_id}/decisions/override': {
    post: ApiOperations['override_ai_decision_api_v1_simulations__simulation_id__decisions_override_post']
  }
  '/api/v1/simulations/{simulation_id}/detail': {
    get: ApiOperations['get_simulation_detail_api_v1_simulations__simulation_id__detail_get']
  }
  '/api/v1/simulations/{simulation_id}/explain/{hour}': {
    get: ApiOperations['explain_hour_api_v1_simulations__simulation_id__explain__hour__get']
  }
  '/api/v1/simulations/{simulation_id}/explanations': {
    get: ApiOperations['get_shap_explanation_api_v1_simulations__simulation_id__explanations_get']
    post: ApiOperations['trigger_shap_computation_api_v1_simulations__simulation_id__explanations_post']
  }
  '/api/v1/simulations/{simulation_id}/explanations/summary': {
    get: ApiOperations['get_shap_summary_api_v1_simulations__simulation_id__explanations_summary_get']
  }
  '/api/v1/simulations/{simulation_id}/extract-rules': {
    post: ApiOperations['extract_rules_api_v1_simulations__simulation_id__extract_rules_post']
  }
  '/api/v1/simulations/{simulation_id}/extracted-rules': {
    get: ApiOperations['get_extracted_rules_api_v1_simulations__simulation_id__extracted_rules_get']
  }
  '/api/v1/simulations/{simulation_id}/rerun': {
    post: ApiOperations['rerun_simulation_api_v1_simulations__simulation_id__rerun_post']
  }
  '/api/v1/simulations/{simulation_id}/status': {
    get: ApiOperations['get_simulation_status_api_v1_simulations__simulation_id__status_get']
  }
  '/api/v1/simulations/{simulation_id}/stream': {
    get: ApiOperations['stream_simulation_progress_api_v1_simulations__simulation_id__stream_get']
  }
  '/api/v1/workspaces': {
    get: ApiOperations['list_workspaces_api_v1_workspaces_get']
    post: ApiOperations['create_workspace_api_v1_workspaces_post']
  }
  '/api/v1/workspaces/{workspace_id}': {
    get: ApiOperations['get_workspace_api_v1_workspaces__workspace_id__get']
    patch: ApiOperations['update_workspace_api_v1_workspaces__workspace_id__patch']
    delete: ApiOperations['delete_workspace_api_v1_workspaces__workspace_id__delete']
  }
  '/api/v1/workspaces/{workspace_id}/invites': {
    get: ApiOperations['list_invites_api_v1_workspaces__workspace_id__invites_get']
    post: ApiOperations['send_invite_api_v1_workspaces__workspace_id__invites_post']
  }
  '/api/v1/workspaces/{workspace_id}/invites/{invite_id}': {
    delete: ApiOperations['revoke_invite_api_v1_workspaces__workspace_id__invites__invite_id__delete']
  }
  '/api/v1/workspaces/{workspace_id}/invites/{invite_id}/resend': {
    post: ApiOperations['resend_invite_api_v1_workspaces__workspace_id__invites__invite_id__resend_post']
  }
  '/api/v1/workspaces/{workspace_id}/members': {
    get: ApiOperations['list_members_api_v1_workspaces__workspace_id__members_get']
  }
  '/api/v1/workspaces/{workspace_id}/members/{user_id}': {
    patch: ApiOperations['update_member_role_api_v1_workspaces__workspace_id__members__user_id__patch']
    delete: ApiOperations['remove_member_api_v1_workspaces__workspace_id__members__user_id__delete']
  }
}
