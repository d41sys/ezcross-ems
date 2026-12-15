import { apiFetch, apiFetchBlob } from '@/lib/api/core'

export type ReportScope = 'environment' | 'portfolio'
export type ReportRolePreset = 'business' | 'research'
export type ReportFormat = 'json' | 'html' | 'xlsx'

export interface EnvironmentSimulationOption {
  simulation_id: number
  strategy_name: string
  scenario_name: string
  algorithm: string
  total_cost_eur: number | null
  completed_at: string | null
}

export interface PortfolioEnvironmentRow {
  environment_id: number
  environment_name: string
  country: string
  environment_type: string
  building_count: number
  asset_count: number
  installed_pv_kwp: number
  installed_bess_kwh: number
  simulation_count: number
  experiment_count: number
  latest_simulation_id: number | null
  latest_algorithm: string | null
  total_cost_eur: number | null
  baseline_cost_eur: number | null
  cost_savings_eur: number | null
  cost_savings_pct: number | null
  peak_import_kw: number | null
  self_sufficiency_pct: number | null
  co2_kg: number | null
  rank: number | null
  scorecard_composite_score: number | null
  simulations: EnvironmentSimulationOption[]
}

export interface PortfolioScorecardLeaderboardEntry {
  rank: number
  environment_id: number
  environment_name: string
  score: number
}

export interface PortfolioScorecardSynthesis {
  method: string
  benchmarked_count: number
  best_environment_id: number | null
  best_environment_name: string | null
  pareto_frontier_ids: number[]
  top_rank_stability_rate: number
  rank_reversal_detected: boolean
  criteria_weights: Record<string, number>
  leaderboard: PortfolioScorecardLeaderboardEntry[]
  mean_metric_coverage_ratio: number | null
}

export interface PortfolioSummaryResponse {
  workspace_id: number | null
  workspace_name: string
  environment_count: number
  total_buildings: number
  total_assets: number
  total_pv_kwp: number
  total_bess_kwh: number
  fleet_total_cost_eur: number | null
  fleet_cost_savings_eur: number | null
  avg_self_sufficiency_pct: number | null
  fleet_co2_kg: number | null
  environments: PortfolioEnvironmentRow[]
  scorecard: PortfolioScorecardSynthesis | null
}

export interface ReportGenerateRequest {
  report_scope: ReportScope
  role_preset: ReportRolePreset
  format: ReportFormat
  environment_id?: number | null
  workspace_id?: number | null
  baseline_simulation_id?: number | null
  candidate_simulation_id?: number | null
}

export interface ReportKpiDeltaRow {
  metric: string
  label: string
  unit: string
  baseline: number | null
  candidate: number | null
  delta: number | null
  delta_pct: number | null
  direction: 'cost' | 'benefit' | 'neutral'
}

export interface ReportAssetRow {
  asset_id: number
  name: string
  asset_type: string
  capacity_kw: number
  storage_kwh: number | null
  efficiency: number | null
}

export interface ReportJsonPayload {
  report_id: string
  generated_at: string
  report_scope: ReportScope
  role_preset: ReportRolePreset
  title: string
  subtitle: string
  executive_summary: string[]
  metadata: Record<string, unknown>
  kpi_comparison: ReportKpiDeltaRow[]
  assets_fleet: ReportAssetRow[]
  portfolio_environments: PortfolioEnvironmentRow[]
  dispatch_summary: Record<string, unknown> | null
  dispatch_sample: Record<string, unknown>[]
  provenance: Record<string, unknown>
  scorecard: Record<string, unknown> | null
}

export interface DownloadedReportFile {
  blob: Blob
  filename: string
}

export function getPortfolioSummary(
  token: string,
  workspaceId?: number | null,
): Promise<PortfolioSummaryResponse> {
  const qs =
    typeof workspaceId === 'number' && Number.isInteger(workspaceId) && workspaceId > 0
      ? `?workspace_id=${workspaceId}`
      : ''
  return apiFetch<PortfolioSummaryResponse>(`/portfolio/summary${qs}`, {
    token,
    cache: 'no-store',
  })
}

export function generateReportJson(
  token: string,
  payload: Omit<ReportGenerateRequest, 'format'>,
): Promise<ReportJsonPayload> {
  return apiFetch<ReportJsonPayload>('/reports/generate', {
    method: 'POST',
    token,
    body: JSON.stringify({ ...payload, format: 'json' }),
  })
}

function defaultReportFilename(payload: ReportGenerateRequest): string {
  const scopePart =
    payload.report_scope === 'environment' && payload.environment_id
      ? `study-env-${payload.environment_id}`
      : payload.workspace_id
        ? `portfolio-ws-${payload.workspace_id}`
        : 'portfolio'
  return `digires-${scopePart}-${payload.role_preset}.${payload.format}`
}

export async function downloadReportFile(
  token: string,
  payload: ReportGenerateRequest,
): Promise<DownloadedReportFile> {
  const blob = await apiFetchBlob('/reports/generate', {
    method: 'POST',
    token,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return {
    blob,
    filename: defaultReportFilename(payload),
  }
}

export async function generateReportHtml(
  token: string,
  payload: Omit<ReportGenerateRequest, 'format'>,
): Promise<string> {
  const { blob } = await downloadReportFile(token, {
    ...payload,
    format: 'html',
  })
  return blob.text()
}
