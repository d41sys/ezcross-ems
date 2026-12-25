/**
 * Transport seam between the agent store and a backend (plan §b).
 * `connect` streams {@link AgentFrame}s into `emit` until the returned
 * disconnect function is called. Commands map to omp `GuestFrame`s
 * (`prompt`, `abort`, `ui-response`) plus EMS-only actions.
 */

import type { AgentPlan } from '@/types/agent'
import type { AgentFrame } from './frames'
import type { QuestionAnswer } from './questions'

interface AgentSourceCapabilities {
  /** The source can abort a running agent turn (shows Stop). */
  abort: boolean
  /** The source emits `message_update` token streams. */
  stream: boolean
}

export interface AgentSource {
  readonly capabilities: AgentSourceCapabilities
  connect(conversationId: number | null, emit: (frame: AgentFrame) => void): () => void
  prompt(text: string): Promise<void>
  abort(): Promise<void>
  /** Sends all answered questions as one message; each source picks the format (`lib/agent/questions.ts`). */
  answer(pairs: readonly QuestionAnswer[]): Promise<void>
  updateInput(field: string, value: unknown): Promise<void>
  approvePlan(plan: Pick<AgentPlan, 'id' | 'version' | 'content_hash'>): Promise<void>
  cancelRun(runId: number): Promise<void>
  /**
   * Sources whose session lives on a server start the next conversation there; the store is reset
   * by the caller once this resolves true. Resolves false when the host refused (a run is active)
   * or the connection is not open. Sources without it are reset locally and reconnected.
   */
  newConversation?(): Promise<boolean>
  /** Opens the sign-in of the model's account in the user's browser; progress arrives as frames. */
  signInToModel?(): Promise<void>
  /** Picks the model, and optionally its reasoning level, for the next prompts; the result arrives as a frame. */
  setModel?(id: string, level?: string): Promise<void>
}
