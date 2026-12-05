/** Agent domain types — mirrors backend/app/schemas/agent.py */

export type ConversationState = 'collecting' | 'planning' | 'running' | 'completed' | 'failed' | 'cancelled' | 'archived'
export type PlanState = 'collecting' | 'valid' | 'proposed' | 'approved' | 'superseded' | 'revoked'
type RunState = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
type InputStatus = 'proposed' | 'confirmed' | 'invalid' | 'unavailable'

export interface AgentConversation {
  id: number
  workspace_id: number
  owner_id: number
  title: string
  state: ConversationState
  created_at: string
  updated_at: string
}

export interface AgentMessage {
  id: number
  conversation_id: number
  role: 'user' | 'assistant' | 'system'
  message_type: string
  content: string
  entity_refs: Record<string, unknown>[]
  citations: Record<string, unknown>[]
  reasoning_summary?: string | null
  reasoning_duration_s?: number | null
  created_at: string
}

export interface InputCard {
  field: string
  value: unknown
  status: InputStatus
  label?: string
  error?: string | null
}

export interface AgentPlan {
  id: number
  conversation_id: number
  version: number
  content_hash: string
  payload: Record<string, unknown>
  state: PlanState
  approved_by: number | null
  approved_at: string | null
  created_at: string
  /** Unified diff against the previous plan version (present only on revisions). */
  diff?: string | null
  diff_additions?: number | null
  diff_deletions?: number | null
}

export interface AgentRun {
  id: number
  plan_id: number
  status: RunState
  idempotency_key: string
  /** Set once cancellation was requested; the run may still be `running` until the worker stops. */
  cancellation_requested_at?: string | null
  finished_at?: string | null
  /** Child experiments already running at cancel time; they finish. Set by the cancel endpoint. */
  running_children?: number
  created_at: string
}

/** POST /plans/{id}/approve: the approved plan, the run it started and the conversation (now running). */
export interface PlanApprovalResponse {
  plan: AgentPlan
  run: AgentRun
  conversation: AgentConversation
}

/** POST /runs/{id}/cancel: the run and its conversation after the cancellation request. */
export interface RunCancelResponse {
  run: AgentRun
  conversation: AgentConversation
}

export interface SendMessageResponse {
  messages: AgentMessage[]
  cards: InputCard[]
  questions: string[] | null
  plan: AgentPlan | null
}

/** Stored state of a past conversation (GET /conversations/{id}/messages). */
export interface ConversationHistoryResponse {
  messages: AgentMessage[]
  cards: InputCard[]
  plan: AgentPlan | null
  /** Latest run of the conversation. */
  run: AgentRun | null
}

export interface AgentEvent {
  sequence: number
  event_type: string
  payload: Record<string, unknown>
}
