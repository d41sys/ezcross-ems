import { WIRE_PROTO, type ClientFrame } from '@/lib/agent/generated/ezc-wire.js'
import { apiFetch } from '@/lib/api/core'
import type {
  AgentConversation,
  AgentPlan,
  ConversationHistoryResponse,
  PlanApprovalResponse,
  RunCancelResponse,
  SendMessageResponse,
} from '@/types/agent'

export async function createConversation(
  token: string,
  title?: string,
): Promise<AgentConversation> {
  return apiFetch<AgentConversation>('/api/v1/agent/conversations', {
    token,
    method: 'POST',
    body: title ? JSON.stringify({ title }) : undefined,
  })
}

export async function getConversation(
  id: number,
  token: string,
): Promise<AgentConversation> {
  return apiFetch<AgentConversation>(`/api/v1/agent/conversations/${id}`, {
    token,
  })
}

export async function listConversations(
  token: string,
  options?: { includeArchived?: boolean },
): Promise<AgentConversation[]> {
  const query = options?.includeArchived ? '?include_archived=true' : ''
  return apiFetch<AgentConversation[]>(`/api/v1/agent/conversations${query}`, {
    token,
  })
}

export async function updateConversation(
  id: number,
  payload: { archived?: boolean; title?: string },
  token: string,
): Promise<AgentConversation> {
  return apiFetch<AgentConversation>(`/api/v1/agent/conversations/${id}`, {
    token,
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deleteConversation(
  id: number,
  token: string,
): Promise<void> {
  await apiFetch<void>(`/api/v1/agent/conversations/${id}`, {
    token,
    method: 'DELETE',
  })
}

export async function getConversationHistory(
  conversationId: number,
  token: string,
): Promise<ConversationHistoryResponse> {
  return apiFetch<ConversationHistoryResponse>(
    `/api/v1/agent/conversations/${conversationId}/messages`,
    { token },
  )
}

export async function sendMessage(
  conversationId: number,
  content: string,
  token: string,
): Promise<SendMessageResponse> {
  return apiFetch<SendMessageResponse>(
    `/api/v1/agent/conversations/${conversationId}/messages`,
    {
      token,
      method: 'POST',
      body: JSON.stringify({ content }),
    },
  )
}

export async function createPlan(
  conversationId: number,
  token: string,
): Promise<AgentPlan> {
  return apiFetch<AgentPlan>(
    `/api/v1/agent/conversations/${conversationId}/plans`,
    {
      token,
      method: 'POST',
    },
  )
}

/** Approves the reviewed plan version and starts its run (idempotent; 409 when stale). */
export async function approvePlan(
  conversationId: number,
  plan: Pick<AgentPlan, 'id' | 'version' | 'content_hash'>,
  token: string,
): Promise<PlanApprovalResponse> {
  return apiFetch<PlanApprovalResponse>(
    `/api/v1/agent/conversations/${conversationId}/plans/${plan.id}/approve`,
    {
      token,
      method: 'POST',
      body: JSON.stringify({ plan_version: plan.version, plan_hash: plan.content_hash }),
    },
  )
}

/**
 * Requests cancellation of a run (idempotent, 202). Queued runs come back
 * `cancelled`; running runs come back with `cancellation_requested_at` set and
 * stop at the worker's next checkpoint. Already-enqueued child experiments keep running.
 */
export async function cancelRun(conversationId: number, runId: number, token: string): Promise<RunCancelResponse> {
  return apiFetch<RunCancelResponse>(`/api/v1/agent/conversations/${conversationId}/runs/${runId}/cancel`, {
    token,
    method: 'POST',
  })
}

export interface WsTicketResponse {
  ticket: string
  expires_in: number
}

export type AgentToolAuthorization = 'user_action' | 'auto_read' | 'auto_write'

export interface AgentToolDefinition {
  name: string
  description: string
  authorization: AgentToolAuthorization
  profiles: string[]
  input_schema: Record<string, unknown>
}

export interface AgentToolExecuteResponse<TResult = Record<string, unknown>> {
  tool_name: string
  authorization: 'auto_read'
  result: TResult
  duration_s: number
}

/** List all allowlisted agent tools and their JSON schemas. */
export async function listAgentTools(token: string): Promise<AgentToolDefinition[]> {
  return apiFetch<AgentToolDefinition[]>('/api/v1/agent/tools', {
    token,
  })
}

/** Execute an allowlisted `auto_read` agent tool scoped to the authenticated user. */
export async function executeAgentReadTool<TResult = Record<string, unknown>>(
  toolName: string,
  args: Record<string, unknown>,
  token: string,
): Promise<AgentToolExecuteResponse<TResult>> {
  return apiFetch<AgentToolExecuteResponse<TResult>>(
    `/api/v1/agent/tools/${encodeURIComponent(toolName)}/execute`,
    {
      token,
      method: 'POST',
      body: JSON.stringify({ arguments: args }),
    },
  )
}

export interface OpenAgentSocketOptions {
  /** JWT from login. */
  token: string
  /** Override `NEXT_PUBLIC_EZC_SERVER_URL` (default `ws://127.0.0.1:8787`). */
  serverUrl?: string
  /** Optional client name carried on hello. */
  name?: string
  /** Injectable WebSocket ctor for unit tests. */
  WebSocketImpl?: typeof WebSocket
}

/**
 * Issue a short-lived WS ticket via the FastAPI backend, open a WebSocket to
 * ezc-server, and send the hello frame. Does not wire into the drawer store.
 */
export async function openAgentSocket(options: OpenAgentSocketOptions): Promise<WebSocket> {
  const ticketRes = await apiFetch<WsTicketResponse>('/api/v1/agent/ws-ticket', {
    token: options.token,
    method: 'POST',
  })
  const serverUrl =
    options.serverUrl ??
    process.env.NEXT_PUBLIC_EZC_SERVER_URL ??
    'ws://127.0.0.1:8787'
  const WS = options.WebSocketImpl ?? WebSocket
  const ws = new WS(serverUrl)
  await new Promise<void>((resolve, reject) => {
    const onOpen = () => {
      cleanup()
      resolve()
    }
    const onError = () => {
      cleanup()
      reject(new Error(`Failed to open agent socket at ${serverUrl}`))
    }
    const cleanup = () => {
      ws.removeEventListener('open', onOpen)
      ws.removeEventListener('error', onError)
    }
    ws.addEventListener('open', onOpen)
    ws.addEventListener('error', onError)
  })
  const hello: Extract<ClientFrame, { t: 'hello' }> = {
    t: 'hello',
    proto: WIRE_PROTO,
    ticket: ticketRes.ticket,
  }
  if (options.name) hello.name = options.name
  ws.send(JSON.stringify(hello))
  return ws
}
