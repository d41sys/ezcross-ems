/** zod mirrors of the EMS domain types carried in tool `details` (types/agent.ts). */
import { z } from 'zod'
import type { AgentPlan, AgentRun, InputCard } from '@/types/agent'

export const RunSchema = z.object({
  id: z.number(),
  plan_id: z.number(),
  status: z.enum(['queued', 'running', 'completed', 'failed', 'cancelled']),
  idempotency_key: z.string(),
  created_at: z.string(),
}) satisfies z.ZodType<AgentRun>

export const InputCardSchema = z.object({
  field: z.string(),
  value: z.unknown(),
  status: z.enum(['proposed', 'confirmed', 'invalid', 'unavailable']),
  label: z.string().optional(),
  error: z.string().nullable().optional(),
}) satisfies z.ZodType<InputCard>

export const PlanSchema = z.object({
  id: z.number(),
  conversation_id: z.number(),
  version: z.number(),
  content_hash: z.string(),
  payload: z.record(z.string(), z.unknown()),
  state: z.enum(['collecting', 'valid', 'proposed', 'approved', 'superseded', 'revoked']),
  approved_by: z.number().nullable(),
  approved_at: z.string().nullable(),
  created_at: z.string(),
  diff: z.string().nullable().optional(),
  diff_additions: z.number().nullable().optional(),
  diff_deletions: z.number().nullable().optional(),
}) satisfies z.ZodType<AgentPlan>

export const DatasetInspectArgsSchema = z.object({
  dataset: z.string().optional(),
  name: z.string().optional(),
  dataset_id: z.union([z.string(), z.number()]).optional(),
  workspace_id: z.number().optional(),
  rows: z.number().int().nonnegative().optional(),
  resolution: z.string().optional(),
})

const DatasetColumnSchema = z.object({
  name: z.string(),
  type: z.string().optional(),
  coverage: z.union([z.number(), z.string()]).optional(),
  resolution: z.string().optional(),
  date_range: z.union([
    z.string(),
    z.tuple([z.string(), z.string()]),
    z.object({ start: z.string(), end: z.string() }),
  ]).optional(),
  start_date: z.string().optional(),
  end_date: z.string().optional(),
  missing_pct: z.number().optional(),
})
export type DatasetColumn = z.infer<typeof DatasetColumnSchema>

export const DatasetInspectDataSchema = z.object({
  dataset: z.string().optional(),
  name: z.string().optional(),
  rows: z.number().int().nonnegative().optional(),
  row_count: z.number().int().nonnegative().optional(),
  resolution: z.string().optional(),
  time_resolution: z.string().optional(),
  date_range: z.union([
    z.string(),
    z.tuple([z.string(), z.string()]),
    z.object({ start: z.string(), end: z.string() }),
  ]).optional(),
  start_date: z.string().optional(),
  end_date: z.string().optional(),
  columns: z.array(DatasetColumnSchema).optional(),
}).passthrough()

export const ExplanationArgsSchema = z.object({
  artifact_id: z.union([z.number(), z.string()]).optional(),
  block_id: z.string().optional(),
  title: z.string().optional(),
}).passthrough()

const EvidenceItemSchema = z.object({
  id: z.union([z.string(), z.number()]).optional(),
  block_id: z.string().optional(),
  kind: z.string().optional(),
  method: z.string().optional(),
  title: z.string().optional(),
  statement: z.string().optional(),
  description: z.string().optional(),
  text: z.string().optional(),
  score: z.number().optional(),
  importance: z.number().optional(),
  units: z.string().optional(),
}).passthrough()
export type EvidenceItem = z.infer<typeof EvidenceItemSchema>

export const ExplanationDataSchema = z.object({
  title: z.string().optional(),
  artifact_title: z.string().optional(),
  target: z.string().optional(),
  workload: z.string().optional(),
  markdown: z.string().optional(),
  explanation: z.string().optional(),
  summary: z.string().optional(),
  content: z.string().optional(),
  evidence: z.array(EvidenceItemSchema).optional(),
  evidence_list: z.array(EvidenceItemSchema).optional(),
  blocks: z.array(EvidenceItemSchema).optional(),
}).passthrough()

// ── Study-archive & baseline-delta read-only tools ────────────────────────────

export const ListEnvironmentsArgsSchema = z.object({
  country: z.string().nullable().optional(),
  limit: z.number().int().positive().optional(),
}).passthrough()

export const StudyEnvironmentRowSchema = z.object({
  id: z.number(),
  name: z.string(),
  country: z.string(),
  environment_type: z.string(),
  status: z.string(),
  building_count: z.number().int().nonnegative(),
  asset_count: z.number().int().nonnegative(),
  simulation_count: z.number().int().nonnegative(),
  latest_simulation_status: z.string().nullable().optional(),
}).passthrough()

export const ListEnvironmentsDataSchema = z.object({
  environments: z.array(StudyEnvironmentRowSchema),
  total: z.number().int().nonnegative(),
}).passthrough()

export const GetEnvironmentSummaryArgsSchema = z.object({
  environment_id: z.number().int().positive().optional(),
}).passthrough()

export const GetEnvironmentSummaryDataSchema = z.object({
  found: z.boolean(),
  environment: z.object({
    id: z.number(),
    name: z.string(),
    description: z.string().nullable().optional(),
    country: z.string(),
    environment_type: z.string(),
    status: z.string(),
    latitude: z.number().nullable().optional(),
    longitude: z.number().nullable().optional(),
  }).passthrough().nullable(),
  buildings: z.array(
    z.object({
      id: z.number(),
      name: z.string(),
      building_type: z.string(),
      floor_area_m2: z.number().nullable().optional(),
      is_energy_hub: z.boolean().optional(),
      lec_id: z.number().nullable().optional(),
    }).passthrough(),
  ).default([]),
  assets: z.array(
    z.object({
      id: z.number(),
      name: z.string(),
      asset_type: z.string(),
      capacity_kw: z.number().nullable().optional(),
      storage_kwh: z.number().nullable().optional(),
      efficiency: z.number().nullable().optional(),
      building_id: z.number().nullable().optional(),
    }).passthrough(),
  ).default([]),
  lecs: z.array(
    z.object({
      id: z.number(),
      name: z.string(),
      transformer_capacity_kw: z.number().nullable().optional(),
    }).passthrough(),
  ).default([]),
  totals: z.object({
    building_count: z.number().int().nonnegative(),
    total_floor_area_m2: z.number(),
    asset_count: z.number().int().nonnegative(),
    total_pv_kw: z.number(),
    total_bess_kwh: z.number(),
    total_bess_kw: z.number(),
  }).passthrough(),
}).passthrough()

export const ListSimulationRunsArgsSchema = z.object({
  environment_id: z.number().int().positive().nullable().optional(),
  status: z.string().nullable().optional(),
  algorithm: z.string().nullable().optional(),
  limit: z.number().int().positive().optional(),
}).passthrough()

export const StudySimulationRowSchema = z.object({
  id: z.number(),
  environment_id: z.number(),
  environment_name: z.string(),
  scenario_name: z.string(),
  strategy_name: z.string(),
  algorithm: z.string(),
  status: z.string(),
  horizon_hours: z.number().int().nonnegative(),
  solve_time_s: z.number().nullable().optional(),
  created_at: z.string().nullable().optional(),
  completed_at: z.string().nullable().optional(),
  kpis: z.record(z.string(), z.unknown()).nullable().optional(),
}).passthrough()

export const ListSimulationRunsDataSchema = z.object({
  simulations: z.array(StudySimulationRowSchema),
  total: z.number().int().nonnegative(),
}).passthrough()

export const CompareRunsBaselineDeltaArgsSchema = z.object({
  candidate_simulation_id: z.number().int().positive().optional(),
  baseline_simulation_id: z.number().int().positive().optional(),
}).passthrough()

const RunRefSchema = z.object({
  id: z.number(),
  algorithm: z.string(),
  strategy_name: z.string(),
  environment_id: z.number(),
}).passthrough()

const DeltaMetricEntrySchema = z.object({
  candidate: z.number(),
  baseline: z.number(),
  delta: z.number(),
  delta_pct: z.number().nullable(),
  direction: z.string(),
  improved: z.boolean().nullable(),
}).passthrough()

const ScorecardObjectiveSchema = z.object({
  objective: z.string(),
  metric: z.string(),
  direction: z.string(),
  target_delta_pct: z.number(),
  delta_pct: z.number().nullable().optional(),
  met: z.boolean().nullable(),
}).passthrough()

export const CompareRunsBaselineDeltaDataSchema = z.object({
  found: z.boolean(),
  reason: z.string().optional(),
  candidate: RunRefSchema.optional(),
  baseline: RunRefSchema.optional(),
  same_environment: z.boolean().optional(),
  metrics: z.record(z.string(), DeltaMetricEntrySchema).optional(),
  scorecard: z.object({
    objectives: z.record(z.string(), ScorecardObjectiveSchema).optional(),
    revenue_streams: z.object({
      streams_separated: z.boolean().optional(),
    }).passthrough().optional(),
    targets_met_count: z.number().int().nonnegative().optional(),
    targets_evaluated_count: z.number().int().nonnegative().optional(),
  }).passthrough().optional(),
}).passthrough()

export const ListStudyReferencesArgsSchema = z.object({
  query: z.string().nullable().optional(),
  limit: z.number().int().positive().optional(),
}).passthrough()

export const ListStudyReferencesDataSchema = z.object({
  datasets: z.array(
    z.object({
      id: z.number(),
      name: z.string(),
      category: z.string(),
      file_type: z.string(),
      row_count: z.number().nullable().optional(),
      created_at: z.string().nullable().optional(),
    }).passthrough(),
  ),
  references: z.array(
    z.object({
      id: z.number(),
      title: z.string(),
      ref_type: z.string(),
      authors: z.string().nullable().optional(),
      year: z.number().nullable().optional(),
      doi: z.string().nullable().optional(),
      created_at: z.string().nullable().optional(),
    }).passthrough(),
  ),
  total_datasets: z.number().int().nonnegative(),
  total_references: z.number().int().nonnegative(),
}).passthrough()
