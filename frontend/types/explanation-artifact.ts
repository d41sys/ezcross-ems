/** Explanation artifact types — mirrors backend schemas */

type ArtifactStatus = 'queued' | 'computing' | 'ready' | 'partial' | 'failed' | 'cancelled'
export type ExplanationMode = 'guided' | 'expert'

export interface ExplanationArtifact {
  id: number
  experiment_id: number
  workspace_id: number
  version: number
  workload: string
  target: string
  scope: string
  provider: string
  method_version: string
  status: ArtifactStatus
  quality_summary: Record<string, { value: number; direction: string }> | null
  error: string | null
  created_at: string
}

export interface ExplanationBlock {
  id: number
  artifact_id: number
  block_id: string
  kind: string
  method: string
  target: string
  units: string
  scope: string
  inline_payload: Record<string, unknown> | null
  payload_ref: Record<string, unknown> | null
  quality: Record<string, unknown> | null
  provenance: Record<string, unknown>
}

export interface ExplanationSelection {
  artifactVersion: number
  scope: string
  target: string
  start: string | null
  end: string | null
  comparison: string | null
  cohort: string | null
  mode: ExplanationMode
}
