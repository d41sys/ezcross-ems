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
