// Adapted from oh-my-pi collab-web packages/wire/src/index.ts (MIT, © Mario Zechner / Stencil Labs)
/**
 * Browser-side mirror of the `ezc-wire` frames the drawer speaks
 * (`harness/packages/ezc-wire/src/types.ts`, `WIRE_PROTO` 2).
 *
 * The frontend is a separate package from the Bun harness workspace and cannot
 * import it (`.ts` extension imports, no shared tsconfig), so the shapes are
 * mirrored here and kept honest by `test/lib/agent/ezc-wire-source.test.ts`,
 * which decodes the NDJSON fixture that `ezc-wire`'s own encoder produces
 * (`harness/packages/ezc-wire/test/fixtures/host-frames.ndjson` and `host-replay.ndjson`,
 * guarded on the harness side). Only the fields the drawer reads are modelled.
 *
 * Decoding is tolerant, unlike the harness codec: an unknown frame tag, bad
 * JSON or a malformed payload yields `null` and the caller skips it, so a newer
 * host never crashes an older drawer.
 */

type HostStopReason = 'stop' | 'length' | 'toolUse' | 'error' | 'aborted'

interface HostTextBlock {
  type: 'text'
  text: string
}

interface HostImageBlock {
  type: 'image'
  data: string
  mimeType: string
}

interface HostThinkingBlock {
  type: 'thinking'
  thinking: string
}

interface HostToolCallBlock {
  type: 'toolCall'
  id: string
  name: string
  arguments: Record<string, unknown>
  intent?: string
}

type HostAssistantBlock = HostTextBlock | HostThinkingBlock | HostToolCallBlock

export type HostMessage =
  | {
      role: 'user'
      content: string | (HostTextBlock | HostImageBlock)[]
      synthetic?: boolean
      timestamp: number
      id?: string
    }
  | {
      role: 'assistant'
      content: HostAssistantBlock[]
      model?: string
      stopReason?: HostStopReason
      errorMessage?: string
      timestamp: number
      id?: string
    }
  | {
      role: 'toolResult'
      toolCallId: string
      toolName: string
      content: (HostTextBlock | HostImageBlock)[]
      details?: unknown
      isError: boolean
      timestamp: number
      id?: string
    }

type HostNoticeLevel = 'info' | 'warning' | 'error'

export type HostAgentEvent =
  | { type: 'agent_start' }
  | { type: 'agent_end' }
  | { type: 'turn_start' }
  | { type: 'turn_end' }
  | { type: 'message_start' | 'message_update' | 'message_end'; message: HostMessage }
  | { type: 'tool_execution_start'; toolCallId: string; toolName: string; args: unknown; intent?: string }
  | { type: 'tool_execution_update'; toolCallId: string; toolName: string; args: unknown; partialResult: unknown }
  | { type: 'tool_execution_end'; toolCallId: string; toolName: string; result: unknown; isError?: boolean }
  | { type: 'notice'; level: HostNoticeLevel; message: string; source?: string }

interface HostSessionState {
  isStreaming: boolean
  queuedMessageCount: number
  sessionId?: string
}

interface HostActiveTool {
  toolCallId: string
  toolName: string
  args: unknown
  intent?: string
}

/** One choice of an `ask_user` question. */
interface HostQuestionOption {
  label: string
  description?: string
}

/** A pre-flight `confirm` issue the user is asked to accept. */
interface HostConfirmIssue {
  id: string
  message: string
}

export type HostFrame =
  | { t: 'welcome'; proto: number; state?: HostSessionState; sessionId?: string }
  | { t: 'event'; event: HostAgentEvent }
  | { t: 'state'; state: HostSessionState }
  | {
      t: 'approval-request'
      id: string
      toolCallId: string
      toolName: string
      args: unknown
      level?: string
      intent?: string
    }
  | {
      t: 'outcome'
      outcome: string
      id?: string
      toolCallId?: string
      toolName?: string
      data?: unknown
      hint?: string
    }
  | { t: 'error'; message: string; code?: string }
  | { t: 'approval-end'; id: string; approved: boolean; reason?: string }
  | {
      t: 'question-request'
      id: string
      question: string
      options: HostQuestionOption[]
      /** Zero-based index of the option the model recommends. */
      recommended?: number
      confirmIssues?: HostConfirmIssue[]
    }
  | { t: 'question-end'; id: string }
  | {
      t: 'snapshot'
      sessionId: string
      isStreaming: boolean
      messages: HostMessage[]
      /** Partial assistant reply of the running turn. */
      stream?: HostMessage
      activeTools: HostActiveTool[]
    }
  | { t: 'bye'; reason?: string }

export type ClientFrame =
  | { t: 'hello'; proto: number; name?: string; ticket?: string }
  | { t: 'prompt'; text: string }
  | { t: 'approve'; id: string }
  | { t: 'deny'; id: string; reason?: string }
  | { t: 'answer'; id: string; selected?: string; custom?: string }
  | { t: 'abort' }
  | { t: 'steer'; text: string }
  | { t: 'followUp'; text: string }
  | { t: 'new_session' }

type Rec = Record<string, unknown>

const isRec = (value: unknown): value is Rec => typeof value === 'object' && value !== null && !Array.isArray(value)
const isStr = (value: unknown): value is string => typeof value === 'string'
const isNum = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

const STOP_REASONS: Record<string, true> = { stop: true, length: true, toolUse: true, error: true, aborted: true }

function parseQuestionOptions(value: unknown): HostQuestionOption[] | null {
  if (!Array.isArray(value)) return null
  const out: HostQuestionOption[] = []
  for (const option of value) {
    if (!isRec(option) || !isStr(option.label)) return null
    out.push({ label: option.label, ...(isStr(option.description) ? { description: option.description } : {}) })
  }
  return out
}

function parseConfirmIssues(value: unknown): HostConfirmIssue[] | null {
  if (!Array.isArray(value)) return null
  const out: HostConfirmIssue[] = []
  for (const issue of value) {
    if (!isRec(issue) || !isStr(issue.id) || !isStr(issue.message)) return null
    out.push({ id: issue.id, message: issue.message })
  }
  return out
}

function parseUserBlocks(value: unknown): (HostTextBlock | HostImageBlock)[] | null {
  if (!Array.isArray(value)) return null
  const out: (HostTextBlock | HostImageBlock)[] = []
  for (const block of value) {
    if (!isRec(block)) return null
    if (block.type === 'text' && isStr(block.text)) out.push({ type: 'text', text: block.text })
    else if (block.type === 'image' && isStr(block.data) && isStr(block.mimeType)) {
      out.push({ type: 'image', data: block.data, mimeType: block.mimeType })
    } else return null
  }
  return out
}

function parseAssistantBlocks(value: unknown): HostAssistantBlock[] | null {
  if (!Array.isArray(value)) return null
  const out: HostAssistantBlock[] = []
  for (const block of value) {
    if (!isRec(block)) return null
    if (block.type === 'text' && isStr(block.text)) out.push({ type: 'text', text: block.text })
    else if (block.type === 'thinking' && isStr(block.thinking)) out.push({ type: 'thinking', thinking: block.thinking })
    else if (block.type === 'toolCall' && isStr(block.id) && isStr(block.name)) {
      out.push({
        type: 'toolCall',
        id: block.id,
        name: block.name,
        // Arguments stream in as partial JSON; a non-object means "none yet".
        arguments: isRec(block.arguments) ? block.arguments : {},
        ...(isStr(block.intent) ? { intent: block.intent } : {}),
      })
    } else return null
  }
  return out
}

function parseMessage(value: unknown): HostMessage | null {
  if (!isRec(value) || !isNum(value.timestamp)) return null
  const id = isStr(value.id) ? { id: value.id } : {}
  if (value.role === 'user') {
    const content = isStr(value.content) ? value.content : parseUserBlocks(value.content)
    if (content === null) return null
    return {
      role: 'user',
      content,
      ...(value.synthetic === true ? { synthetic: true } : {}),
      timestamp: value.timestamp,
      ...id,
    }
  }
  if (value.role === 'assistant') {
    const content = parseAssistantBlocks(value.content)
    if (content === null) return null
    return {
      role: 'assistant',
      content,
      ...(isStr(value.model) ? { model: value.model } : {}),
      ...(isStr(value.stopReason) && STOP_REASONS[value.stopReason] === true
        ? { stopReason: value.stopReason as HostStopReason }
        : {}),
      ...(isStr(value.errorMessage) ? { errorMessage: value.errorMessage } : {}),
      timestamp: value.timestamp,
      ...id,
    }
  }
  if (value.role === 'toolResult') {
    const content = parseUserBlocks(value.content)
    if (content === null || !isStr(value.toolCallId) || !isStr(value.toolName)) return null
    return {
      role: 'toolResult',
      toolCallId: value.toolCallId,
      toolName: value.toolName,
      content,
      ...(value.details !== undefined ? { details: value.details } : {}),
      isError: value.isError === true,
      timestamp: value.timestamp,
      ...id,
    }
  }
  return null
}

function parseEvent(value: unknown): HostAgentEvent | null {
  if (!isRec(value) || !isStr(value.type)) return null
  switch (value.type) {
    case 'agent_start':
    case 'agent_end':
    case 'turn_start':
    case 'turn_end':
      return { type: value.type }
    case 'message_start':
    case 'message_update':
    case 'message_end': {
      const message = parseMessage(value.message)
      return message ? { type: value.type, message } : null
    }
    case 'tool_execution_start':
      if (!isStr(value.toolCallId) || !isStr(value.toolName)) return null
      return {
        type: 'tool_execution_start',
        toolCallId: value.toolCallId,
        toolName: value.toolName,
        args: value.args,
        ...(isStr(value.intent) ? { intent: value.intent } : {}),
      }
    case 'tool_execution_update':
      if (!isStr(value.toolCallId) || !isStr(value.toolName)) return null
      return {
        type: 'tool_execution_update',
        toolCallId: value.toolCallId,
        toolName: value.toolName,
        args: value.args,
        partialResult: value.partialResult,
      }
    case 'tool_execution_end':
      if (!isStr(value.toolCallId) || !isStr(value.toolName)) return null
      return {
        type: 'tool_execution_end',
        toolCallId: value.toolCallId,
        toolName: value.toolName,
        result: value.result,
        ...(typeof value.isError === 'boolean' ? { isError: value.isError } : {}),
      }
    case 'notice':
      if (!isStr(value.message) || (value.level !== 'info' && value.level !== 'warning' && value.level !== 'error')) {
        return null
      }
      return {
        type: 'notice',
        level: value.level,
        message: value.message,
        ...(isStr(value.source) ? { source: value.source } : {}),
      }
    default:
      return null
  }
}

function parseActiveTool(value: unknown): HostActiveTool[] {
  if (!isRec(value) || !isStr(value.toolCallId) || !isStr(value.toolName)) return []
  return [
    {
      toolCallId: value.toolCallId,
      toolName: value.toolName,
      args: value.args,
      ...(isStr(value.intent) ? { intent: value.intent } : {}),
    },
  ]
}

function parseState(value: unknown): HostSessionState | null {
  if (!isRec(value) || typeof value.isStreaming !== 'boolean') return null
  return {
    isStreaming: value.isStreaming,
    queuedMessageCount: isNum(value.queuedMessageCount) ? value.queuedMessageCount : 0,
    ...(isStr(value.sessionId) ? { sessionId: value.sessionId } : {}),
  }
}

/** Decodes one host frame (a JSON text or an already parsed value); `null` for anything the drawer cannot use. */
export function parseHostFrame(input: unknown): HostFrame | null {
  let value: unknown = input
  if (isStr(input)) {
    try {
      value = JSON.parse(input)
    } catch {
      return null
    }
  }
  if (!isRec(value) || !isStr(value.t)) return null
  switch (value.t) {
    case 'welcome': {
      if (!isNum(value.proto)) return null
      const state = value.state === undefined ? null : parseState(value.state)
      return {
        t: 'welcome',
        proto: value.proto,
        ...(state ? { state } : {}),
        ...(isStr(value.sessionId) ? { sessionId: value.sessionId } : {}),
      }
    }
    case 'event': {
      const event = parseEvent(value.event)
      return event ? { t: 'event', event } : null
    }
    case 'state': {
      const state = parseState(value.state)
      return state ? { t: 'state', state } : null
    }
    case 'approval-request':
      if (!isStr(value.id) || !isStr(value.toolCallId) || !isStr(value.toolName)) return null
      return {
        t: 'approval-request',
        id: value.id,
        toolCallId: value.toolCallId,
        toolName: value.toolName,
        args: value.args,
        ...(isStr(value.level) ? { level: value.level } : {}),
        ...(isStr(value.intent) ? { intent: value.intent } : {}),
      }
    case 'outcome':
      if (!isStr(value.outcome)) return null
      return {
        t: 'outcome',
        outcome: value.outcome,
        ...(isStr(value.id) ? { id: value.id } : {}),
        ...(isStr(value.toolCallId) ? { toolCallId: value.toolCallId } : {}),
        ...(isStr(value.toolName) ? { toolName: value.toolName } : {}),
        ...(value.data !== undefined ? { data: value.data } : {}),
        ...(isStr(value.hint) ? { hint: value.hint } : {}),
      }
    case 'error':
      if (!isStr(value.message)) return null
      return { t: 'error', message: value.message, ...(isStr(value.code) ? { code: value.code } : {}) }
    case 'approval-end':
      if (!isStr(value.id) || typeof value.approved !== 'boolean') return null
      return {
        t: 'approval-end',
        id: value.id,
        approved: value.approved,
        ...(isStr(value.reason) ? { reason: value.reason } : {}),
      }
    case 'question-request': {
      if (!isStr(value.id) || !isStr(value.question)) return null
      const options = parseQuestionOptions(value.options)
      const confirmIssues = value.confirmIssues === undefined ? undefined : parseConfirmIssues(value.confirmIssues)
      if (options === null || confirmIssues === null) return null
      return {
        t: 'question-request',
        id: value.id,
        question: value.question,
        options,
        ...(isNum(value.recommended) ? { recommended: value.recommended } : {}),
        ...(confirmIssues ? { confirmIssues } : {}),
      }
    }
    case 'question-end':
      return isStr(value.id) ? { t: 'question-end', id: value.id } : null
    case 'snapshot': {
      if (!isStr(value.sessionId) || typeof value.isStreaming !== 'boolean' || !Array.isArray(value.messages)) return null
      const stream = value.stream === undefined ? null : parseMessage(value.stream)
      return {
        t: 'snapshot',
        sessionId: value.sessionId,
        isStreaming: value.isStreaming,
        // One unreadable message must not blank the whole transcript.
        messages: value.messages.flatMap(m => {
          const message = parseMessage(m)
          return message ? [message] : []
        }),
        ...(stream ? { stream } : {}),
        activeTools: Array.isArray(value.activeTools) ? value.activeTools.flatMap(parseActiveTool) : [],
      }
    }
    case 'bye':
      return { t: 'bye', ...(isStr(value.reason) ? { reason: value.reason } : {}) }
    default:
      return null
  }
}
