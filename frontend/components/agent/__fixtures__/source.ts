import type { AgentFrame } from '@/lib/agent/frames'
import type { AgentSource } from '@/lib/agent/source'

export interface FixtureStep {
  frame: AgentFrame
  /** Delay before this frame, relative to the previous one. */
  delayMs: number
}

/**
 * Replays a frame script on `connect`, including streamed `message_update`s.
 * Commands resolve immediately and record their calls for assertions.
 */
export function fixtureSource(script: FixtureStep[]): AgentSource & { calls: { method: string; args: unknown[] }[] } {
  const calls: { method: string; args: unknown[] }[] = []
  const record =
    (method: string) =>
    async (...args: unknown[]) => {
      calls.push({ method, args })
    }
  return {
    capabilities: { abort: true, stream: true },
    calls,
    connect(_conversationId, emit) {
      let cancelled = false
      let timer: number | undefined
      const play = (index: number) => {
        if (cancelled || index >= script.length) return
        timer = window.setTimeout(() => {
          if (cancelled) return
          emit(script[index].frame)
          play(index + 1)
        }, script[index].delayMs)
      }
      play(0)
      return () => {
        cancelled = true
        clearTimeout(timer)
      }
    },
    prompt: record('prompt'),
    abort: record('abort'),
    answer: record('answer'),
    updateInput: record('updateInput'),
    approvePlan: record('approvePlan'),
    cancelRun: record('cancelRun'),
  }
}

/**
 * Cuts `text` into model-like deltas: uneven sizes (a word, a clause, a burst of
 * forty characters) with uneven gaps, deterministic so stories and tests replay
 * the same way.
 */
function burstyDeltas(text: string): { text: string; delayMs: number }[] {
  const sizes = [3, 9, 2, 14, 6, 41, 5, 11, 4, 27, 8, 3, 18, 7]
  const gaps = [180, 40, 60, 35, 220, 30, 45, 90, 25, 140, 50, 35, 70, 300]
  const out: { text: string; delayMs: number }[] = []
  let end = 0
  for (let i = 0; end < text.length; i++) {
    end = Math.min(text.length, end + sizes[i % sizes.length])
    out.push({ text: text.slice(0, end), delayMs: gaps[i % gaps.length] })
  }
  return out
}

const T0 = Date.parse('2026-09-22T08:14:00Z')

/** One full turn: user prompt, streamed reply, a tool call, EMS state, notice. */
export const streamedTurnScript: FixtureStep[] = [
  { delayMs: 0, frame: { t: 'event', event: { type: 'agent_start' } } },
  {
    delayMs: 0,
    frame: {
      t: 'event',
      event: { type: 'message_end', message: { role: 'user', id: 'msg_1', content: 'Plan a peak-shaving study for Amsterdam-Noord.', timestamp: T0 } },
    },
  },
  ...['I will', 'I will check the', 'I will check the available datasets first.'].map(
    (text, i): FixtureStep => ({
      delayMs: 120,
      frame: {
        t: 'event',
        event: { type: i === 0 ? 'message_start' : 'message_update', message: { role: 'assistant', id: 'turn_2', content: [{ type: 'text', text }], timestamp: T0 + 1000 } },
      },
    }),
  ),
  {
    delayMs: 120,
    frame: {
      t: 'event',
      event: {
        type: 'message_end',
        message: {
          role: 'assistant',
          id: 'msg_2',
          content: [
            { type: 'text', text: 'I will check the available datasets first.' },
            { type: 'toolCall', id: 'call_1', name: 'dataset_inspect', arguments: { workspace_id: 4 } },
          ],
          stopReason: 'toolUse',
          timestamp: T0 + 1000,
        },
      },
    },
  },
  { delayMs: 0, frame: { t: 'ems', kind: 'reasoning_summary', messageId: 'msg_2', summary: 'Needs load and PV profiles before planning.', duration_s: 4 } },
  { delayMs: 50, frame: { t: 'event', event: { type: 'tool_execution_start', toolCallId: 'call_1', toolName: 'dataset_inspect', args: { workspace_id: 4 } } } },
  {
    delayMs: 150,
    frame: { t: 'event', event: { type: 'tool_execution_update', toolCallId: 'call_1', toolName: 'dataset_inspect', args: { workspace_id: 4 }, partialResult: { scanned: 2 } } },
  },
  {
    delayMs: 150,
    frame: { t: 'event', event: { type: 'tool_execution_end', toolCallId: 'call_1', toolName: 'dataset_inspect', result: { outcome: 'ok', details: { datasets: 3 } } } },
  },
  {
    delayMs: 0,
    frame: {
      t: 'event',
      event: {
        type: 'message_end',
        message: { role: 'toolResult', id: 'msg_3', toolCallId: 'call_1', toolName: 'dataset_inspect', content: [{ type: 'text', text: '3 datasets' }], isError: false, timestamp: T0 + 2000 },
      },
    },
  },
  { delayMs: 50, frame: { t: 'ems', kind: 'specialist', task_name: 'forecast', status: 'running' } },
  { delayMs: 50, frame: { t: 'ems', kind: 'questions', questions: ['Which battery capacity should I assume?'] } },
  { delayMs: 50, frame: { t: 'event', event: { type: 'notice', level: 'info', message: 'Using 2025 load profile.' } } },
  { delayMs: 50, frame: { t: 'event', event: { type: 'agent_end' } } },
]

const STREAMED_REPLY = [
  'For **Amsterdam-Noord** I will compare two dispatch strategies over July 2026:',
  '',
  '1. **MILP (HiGHS)**: optimal schedule against day-ahead prices.',
  '2. **Rule-based SOC**: charge on PV surplus, discharge above the 630 kW limit.',
  '',
  'Both runs use the same load and PV profiles, so the peak-import difference comes from the strategy alone.',
].join('\n')

/** A longer reply streamed in uneven bursts, as a real provider delivers it. */
export const realisticStreamScript: FixtureStep[] = [
  { delayMs: 0, frame: { t: 'event', event: { type: 'agent_start' } } },
  {
    delayMs: 0,
    frame: { t: 'event', event: { type: 'message_end', message: { role: 'user', id: 'msg_10', content: 'Compare MILP and rule-based dispatch for July.', timestamp: T0 } } },
  },
  ...burstyDeltas(STREAMED_REPLY).map(
    ({ text, delayMs }, i): FixtureStep => ({
      delayMs,
      frame: {
        t: 'event',
        event: { type: i === 0 ? 'message_start' : 'message_update', message: { role: 'assistant', id: 'turn_11', content: [{ type: 'text', text }], timestamp: T0 + 1000 } },
      },
    }),
  ),
  {
    delayMs: 60,
    frame: {
      t: 'event',
      event: { type: 'message_end', message: { role: 'assistant', id: 'msg_11', content: [{ type: 'text', text: STREAMED_REPLY }], stopReason: 'stop', timestamp: T0 + 1000 } },
    },
  },
  { delayMs: 0, frame: { t: 'event', event: { type: 'agent_end' } } },
]

/**
 * {@link realisticStreamScript} with a 1.5s stall once the first list item is
 * revealed, so the working mark has to show that more is coming.
 */
export const pausedStreamScript: FixtureStep[] = (() => {
  const stall = realisticStreamScript.findIndex(
    step => step.frame.t === 'event' && 'message' in step.frame.event && step.frame.event.type === 'message_update' && JSON.stringify(step.frame.event.message).includes('prices.'),
  )
  return realisticStreamScript.map((step, i) => (i === stall + 1 ? { ...step, delayMs: step.delayMs + 1500 } : step))
})()
