// Adapted from oh-my-pi collab-web packages/wire/src/index.ts (MIT, © Mario Zechner / Stencil Labs)
/**
 * Agent frame contract (schema v1, see docs/research/agent-ui-omp-port-review.md
 * "SSE frame schema"). `t:'event'` carries omp `AgentEvent`s with omp names
 * verbatim; `t:'ems'` carries EMS-only state; `t:'snapshot'` resets the replica.
 * Raw model thinking is never represented: only `reasoning_summary`.
 */

import type { AgentConversation, AgentPlan, AgentRun, InputCard } from '@/types/agent'
import type { ModelOption, ModelSignInState } from './generated/ezc-wire.js'
import type { QuestionChoices } from './questions'

/* ── Content blocks ─────────────────────────────────────────────────── */

interface TextContent {
  type: 'text'
  text: string
}

interface ImageContent {
  type: 'image'
  /** Base64-encoded image data. */
  data: string
  mimeType: string
}

export interface ToolCallContent {
  type: 'toolCall'
  id: string
  name: string
  arguments: Record<string, unknown>
  intent?: string
}

export type AssistantContent = TextContent | ToolCallContent

export type StopReason = 'stop' | 'length' | 'toolUse' | 'error' | 'aborted'

/* ── Messages ───────────────────────────────────────────────────────── */

interface MessageBase {
  /** Stable id: `msg_<db id>` once persisted, `turn_<id>` while streaming. */
  id?: string
  /** Unix timestamp in milliseconds. */
  timestamp: number
}

export interface UserMessage extends MessageBase {
  role: 'user'
  content: string | (TextContent | ImageContent)[]
  synthetic?: boolean
}

export interface AssistantMessage extends MessageBase {
  role: 'assistant'
  content: AssistantContent[]
  model?: string
  stopReason?: StopReason
  errorMessage?: string
}

export interface ToolResultMessage extends MessageBase {
  role: 'toolResult'
  toolCallId: string
  toolName: string
  content: (TextContent | ImageContent)[]
  details?: unknown
  isError: boolean
}

export type WireMessage = UserMessage | AssistantMessage | ToolResultMessage

/* ── Entries ────────────────────────────────────────────────────────── */

interface MessageEntry {
  type: 'message'
  id: string
  message: WireMessage
}

interface CustomMessageEntry {
  type: 'custom_message'
  id: string
  customType: string
  content: string | (TextContent | ImageContent)[]
  details?: unknown
  display: boolean
}

export type AgentEntry = MessageEntry | CustomMessageEntry

/* ── Events (omp AgentEvent, handled subset) ────────────────────────── */

export type NoticeLevel = 'info' | 'warning' | 'error'

export type WireAgentEvent =
  | { type: 'agent_start' }
  | { type: 'agent_end' }
  | { type: 'message_start'; message: WireMessage }
  /** Carries the FULL accumulating partial message, no delta tracking. */
  | { type: 'message_update'; message: WireMessage }
  | { type: 'message_end'; message: WireMessage }
  | { type: 'tool_execution_start'; toolCallId: string; toolName: string; args: unknown; intent?: string }
  | { type: 'tool_execution_update'; toolCallId: string; toolName: string; args: unknown; partialResult: unknown }
  | { type: 'tool_execution_end'; toolCallId: string; toolName: string; result: unknown; isError?: boolean }
  | { type: 'notice'; level: NoticeLevel; message: string; source?: string }

/* ── EMS frames ─────────────────────────────────────────────────────── */

export type SpecialistStatus = 'pending' | 'running' | 'completed' | 'failed' | 'retrying' | 'cancelled'

interface SpecialistUsage {
  tokens?: number
  cost?: number
  durationMs?: number
}

/**
 * omp-like snapshot for a delegated specialist agent.
 * Matches wire AgentSnapshot / AgentProgress fields relevant to EMS specialists.
 */
export interface SpecialistSnapshot {
  id: string
  taskName: string
  status: SpecialistStatus
  purpose?: string
  summary?: string
  error?: string
  startedAt?: string | number
  finishedAt?: string | number
  usage?: SpecialistUsage
  attempt?: number
}

export type EmsFrame =
  | { kind: 'cards'; cards: InputCard[] }
  | { kind: 'plan'; plan: AgentPlan | null }
  /** `choices` (by question text) is present only for `ask_user` questions the host offers options for. */
  | { kind: 'questions'; questions: string[] | null; choices?: Readonly<Record<string, QuestionChoices>> }
  | { kind: 'run'; run: AgentRun | null }
  /** Server-side conversation update (state after approve / cancel) without touching the transcript. */
  | { kind: 'conversation'; conversation: AgentConversation }
  | {
      kind: 'specialist'
      id?: string
      task_name: string
      status: SpecialistStatus
      purpose?: string
      summary?: string
      error?: string
      started_at?: string | number
      finished_at?: string | number
      usage?: SpecialistUsage
      attempt?: number
    }
  /** The model's account needs a sign-in; `null` once it has one. */
  | { kind: 'model-sign-in'; signIn: ModelSignInState | null }
  | { kind: 'model'; model: AgentModel | null }
  /** `null` until the agent reports a count for this conversation. */
  | { kind: 'context'; usage: AgentContextUsage | null }
  | { kind: 'reasoning_summary'; messageId: string; summary: string; duration_s: number }

/* ── Snapshot ───────────────────────────────────────────────────────── */

/** How much of the model's context window the conversation fills, as the agent counts it. */
export interface AgentContextUsage {
  tokens: number
  contextWindow: number
}

/** The model that answers the next prompt, and what else could. */
export interface AgentModel {
  id: string
  name: string
  provider: string
  /** Id of the reasoning level in use, one of the option's `levels`. */
  level?: string
  /** Empty while the list is unknown and when the host has one fixed model. */
  options: readonly ModelOption[]
}

export interface ActiveTool {
  toolCallId: string
  toolName: string
  args: unknown
  intent?: string
  partialResult?: unknown
  startedAt: number
}

interface SnapshotFrame {
  conversation: AgentConversation | null
  entries: AgentEntry[]
  working: boolean
  activeTools: ActiveTool[]
  /** Partial reply of the turn that is streaming right now. */
  stream?: AssistantMessage | null
}

/* ── Envelope ───────────────────────────────────────────────────────── */

export type AgentFrame =
  | { t: 'event'; event: WireAgentEvent }
  | ({ t: 'ems' } & EmsFrame)
  | ({ t: 'snapshot' } & SnapshotFrame)
