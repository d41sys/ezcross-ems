import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { WIRE_PROTO } from '@/lib/agent/generated/ezc-wire.js'
import { ezcWireSource, type WireSocket } from '@/lib/agent/ezc-wire-source'
import { parseHostFrame, type HostFrame } from '@/lib/agent/ezc-wire-types'
import type { ActiveTool } from '@/lib/agent/frames'
import { AgentStore, type AgentSnapshot, type ConnectionPhase } from '@/lib/agent/store'

interface RecordedSessionEntry {
  id: string
  file: string
  description: string
  frameCount: number
  clientFrameCount: number
  hostFrameCount: number
  sha256: string
}

interface RecordedSessionManifest {
  wireProtocolVersion: number
  typesSource: {
    path: string
    sha256: string
  }
  coverage: {
    clientFrameTypes: string[]
    hostFrameTypes: string[]
    agentEventTypes: string[]
  }
  sessions: RecordedSessionEntry[]
}

const REPO_ROOT = resolve(process.cwd(), '..')
const SESSIONS_DIR = resolve(REPO_ROOT, 'harness/packages/ezc-wire/test/fixtures/recorded-sessions')
const MANIFEST_PATH = resolve(SESSIONS_DIR, 'MANIFEST.json')
const FIXED_TIME_MS = 1_700_000_000_000

function sha256(content: Buffer | string): string {
  return createHash('sha256').update(content).digest('hex')
}

function readManifest(): RecordedSessionManifest {
  return JSON.parse(readFileSync(MANIFEST_PATH, 'utf8')) as RecordedSessionManifest
}

function readSessionLines(file: string): string[] {
  return readFileSync(resolve(SESSIONS_DIR, file), 'utf8').trimEnd().split('\n')
}

class FakeSocket {
  readyState = 1
  sent: string[] = []
  closed = false
  #listeners = new Map<string, ((event: { data?: unknown }) => void)[]>()

  addEventListener(type: string, fn: (event: { data?: unknown }) => void) {
    this.#listeners.set(type, [...(this.#listeners.get(type) ?? []), fn])
  }

  removeEventListener() {}

  send(data: string) {
    this.sent.push(data)
  }

  close() {
    this.closed = true
    this.readyState = 3
  }

  receive(raw: string) {
    for (const fn of this.#listeners.get('message') ?? []) fn({ data: raw })
  }
}

interface SerializableWorkbenchState {
  phase: ConnectionPhase
  entries: AgentSnapshot['entries']
  stream: AgentSnapshot['stream']
  streamDone: boolean
  activeTools: [string, ActiveTool][]
  working: boolean
  queuedCount: number
  notices: AgentSnapshot['notices']
  questions: AgentSnapshot['questions']
  questionChoices: AgentSnapshot['questionChoices']
}

function serializeSnapshot(snap: AgentSnapshot): SerializableWorkbenchState {
  return {
    phase: snap.phase,
    entries: snap.entries,
    stream: snap.stream,
    streamDone: snap.streamDone,
    activeTools: [...snap.activeTools.entries()],
    working: snap.working,
    queuedCount: snap.queuedCount,
    notices: snap.notices,
    questions: snap.questions,
    questionChoices: snap.questionChoices,
  }
}

interface ReplayStep {
  frameIndex: number
  tag: HostFrame['t']
  state: SerializableWorkbenchState
}

interface ReplayResult {
  socketCount: number
  hostFrameCount: number
  trajectory: ReplayStep[]
  finalState: SerializableWorkbenchState
}

async function replayHostLines(
  hostLines: { line: string; frame: HostFrame }[],
  options: { batched?: boolean } = {},
): Promise<ReplayResult> {
  vi.setSystemTime(FIXED_TIME_MS)
  const store = new AgentStore({
    now: () => FIXED_TIME_MS,
    schedule: cb => {
      cb()
      return () => {}
    },
  })
  const sockets: FakeSocket[] = []
  const openSocket = vi.fn(async () => {
    const socket = new FakeSocket()
    sockets.push(socket)
    return socket as unknown as WireSocket
  })
  const source = ezcWireSource({
    getToken: () => 'jwt',
    openSocket,
    onPhase: phase => store.setPhase(phase),
  })
  const disconnect = source.connect(null, frame => store.applyFrameForTest(frame))
  await vi.advanceTimersByTimeAsync(0)

  const trajectory: ReplayStep[] = []
  let activeSocketIndex = 0

  if (options.batched) {
    // Group consecutive lines between `bye` boundaries and deliver each segment as one NDJSON payload.
    const segments: string[][] = [[]]
    for (const { line, frame } of hostLines) {
      segments[segments.length - 1]!.push(line)
      if (frame.t === 'bye') segments.push([])
    }
    for (let segIdx = 0; segIdx < segments.length; segIdx++) {
      const seg = segments[segIdx]!
      if (seg.length === 0) continue
      sockets[activeSocketIndex]!.receive(`${seg.join('\n')}\n`)
      const hasBye = seg.some(line => parseHostFrame(line)?.t === 'bye')
      if (hasBye && segIdx < segments.length - 1 && segments[segIdx + 1]!.length > 0) {
        await vi.advanceTimersByTimeAsync(1_000)
        activeSocketIndex = sockets.length - 1
      }
    }
  } else {
    for (let i = 0; i < hostLines.length; i++) {
      const { line, frame } = hostLines[i]!
      sockets[activeSocketIndex]!.receive(line)
      trajectory.push({
        frameIndex: i,
        tag: frame.t,
        state: serializeSnapshot(store.getSnapshot()),
      })
      if (frame.t === 'bye' && i < hostLines.length - 1) {
        await vi.advanceTimersByTimeAsync(1_000)
        activeSocketIndex = sockets.length - 1
      }
    }
  }

  const finalState = serializeSnapshot(store.getSnapshot())
  disconnect()
  return {
    socketCount: sockets.length,
    hostFrameCount: hostLines.length,
    trajectory,
    finalState,
  }
}

const manifest = readManifest()

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(FIXED_TIME_MS)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('generated ezc-wire types & frozen manifest alignment', () => {
  it('keeps frontend/lib/agent/generated/ezc-wire.d.ts in sync with harness/packages/ezc-wire/src/types.ts', () => {
    const generatedDts = readFileSync(resolve(process.cwd(), 'lib/agent/generated/ezc-wire.d.ts'), 'utf8')
    expect(
      generatedDts.startsWith(
        '// Generated from harness/packages/ezc-wire/src/types.ts. Update with pnpm generate:agent-wire.',
      ),
    ).toBe(true)
    expect(generatedDts).toContain('export declare const WIRE_PROTO')
    expect(generatedDts).toContain('export type HostFrame')
    expect(WIRE_PROTO).toBe(manifest.wireProtocolVersion)

    const typesContent = readFileSync(resolve(REPO_ROOT, manifest.typesSource.path))
    expect(sha256(typesContent)).toBe(manifest.typesSource.sha256)
  })

  it('verifies every frozen recorded session file matches its manifest SHA-256 and host frame count', () => {
    for (const session of manifest.sessions) {
      const raw = readFileSync(resolve(SESSIONS_DIR, session.file), 'utf8')
      expect(sha256(raw)).toBe(session.sha256)
      const lines = raw.trimEnd().split('\n')
      expect(lines).toHaveLength(session.frameCount)

      const parsedHost = lines.flatMap(line => {
        const frame = parseHostFrame(line)
        return frame ? [{ line, frame }] : []
      })
      expect(parsedHost).toHaveLength(session.hostFrameCount)
    }
  })
})

describe.each(manifest.sessions)('frontend deterministic replay: $id', session => {
  const lines = readSessionLines(session.file)
  const hostLines = lines.flatMap(line => {
    const frame = parseHostFrame(line)
    return frame ? [{ line, frame }] : []
  })

  it('produces identical workbench store trajectories across repeated fresh replays with zero differences', async () => {
    const runA = await replayHostLines(hostLines)
    const runB = await replayHostLines(hostLines)

    expect(runA.hostFrameCount).toBe(session.hostFrameCount)
    expect(runB.socketCount).toBe(runA.socketCount)
    expect(runB.trajectory).toEqual(runA.trajectory)
    expect(runB.finalState).toEqual(runA.finalState)
  })

  it('produces the exact same final workbench state under batched NDJSON delivery as frame-by-frame delivery', async () => {
    const frameByFrame = await replayHostLines(hostLines)
    const batched = await replayHostLines(hostLines, { batched: true })

    expect(batched.socketCount).toBe(frameByFrame.socketCount)
    expect(batched.finalState).toEqual(frameByFrame.finalState)
  })
})

describe('recorded session workbench state invariants', () => {
  const hostLinesFor = (file: string) =>
    readSessionLines(file).flatMap(line => {
      const frame = parseHostFrame(line)
      return frame ? [{ line, frame }] : []
    })

  it('01-forecast-tool-turn: strips thinking, tracks active tool updates, and settles cleanly', async () => {
    const result = await replayHostLines(hostLinesFor('01-forecast-tool-turn.ndjson'))
    expect(result.socketCount).toBe(1)

    const duringToolUpdate = result.trajectory.find(
      step => step.state.activeTools.some(([, tool]) => tool.partialResult !== undefined),
    )
    expect(duringToolUpdate).toBeDefined()
    expect(duringToolUpdate!.state.activeTools[0]![1].partialResult).toEqual({ stage: 'fit', progress: 0.5 })

    expect(result.finalState.entries.map(e => e.id)).toEqual(['rec-01:0', 'rec-01:1', 'rec-01:2', 'rec-01:3'])
    expect(JSON.stringify(result.finalState.entries)).not.toContain('Inspect Innova hourly cadence')
    expect(result.finalState.activeTools).toEqual([])
    expect(result.finalState.working).toBe(false)
    expect(result.finalState.stream).toBeNull()
    expect(result.finalState.questions).toBeNull()
    expect(result.finalState.notices).toEqual([])
  })

  it('02-approval-allow-and-deny: opens and settles both approval gates and preserves error toolResult + notices', async () => {
    const result = await replayHostLines(hostLinesFor('02-approval-allow-and-deny.ndjson'))
    const approvalSteps = result.trajectory.filter(step => step.tag === 'approval-request')
    expect(approvalSteps).toHaveLength(2)
    expect(approvalSteps[0]!.state.questions).toHaveLength(1)
    expect(approvalSteps[0]!.state.questions![0]).toContain('bess_simulate')
    expect(approvalSteps[1]!.state.questions).toHaveLength(1)
    expect(approvalSteps[1]!.state.questions![0]).toContain('bess_dispatch')

    expect(result.finalState.entries.map(e => e.id)).toEqual([
      'rec-02:0',
      'rec-02:1',
      'rec-02:2',
      'rec-02:3',
      'rec-02:4',
    ])
    const deniedResult = result.finalState.entries[3]!
    expect(deniedResult.type === 'message' && deniedResult.message.role === 'toolResult' && deniedResult.message.isError).toBe(true)
    expect(result.finalState.notices.map(n => ({ level: n.level, message: n.message }))).toEqual([
      { level: 'info', message: 'Approved bess_simulate' },
      { level: 'warning', message: 'Denied bess_dispatch: Simulation only; do not dispatch to lab inverter' },
    ])
    expect(result.finalState.questions).toBeNull()
    expect(result.finalState.working).toBe(false)
  })

  it('03-clarifying-question-and-answer: surfaces question options, recommendation, and confirmIssues then clears on question-end', async () => {
    const result = await replayHostLines(hostLinesFor('03-clarifying-question-and-answer.ndjson'))
    const questionSteps = result.trajectory.filter(step => step.tag === 'question-request')
    expect(questionSteps).toHaveLength(2)

    const firstQuestion = questionSteps[0]!.state
    expect(firstQuestion.questions).toEqual(['Accept these pre-flight issues?'])
    expect(firstQuestion.questionChoices['Accept these pre-flight issues?']).toEqual({
      options: [
        { label: 'Accept', description: 'Proceed with 48h autoregressive rollout' },
        { label: "Don't accept", description: 'Switch to 24h native horizon' },
      ],
      recommended: 0,
      confirmIssues: [{ id: 'tft.rollout', message: "The 48 h horizon is longer than TFT's native 24 h." }],
    })

    expect(result.finalState.entries.map(e => e.id)).toEqual([
      'rec-03:0',
      'rec-03:1',
      'rec-03:2',
      'rec-03:3',
      'rec-03:4',
      'rec-03:5',
      'rec-03:6',
    ])
    const syntheticEntry = result.finalState.entries[5]!
    expect(syntheticEntry.type === 'message' && syntheticEntry.message.role === 'user' && syntheticEntry.message.synthetic).toBe(true)
    expect(result.finalState.questions).toBeNull()
    expect(result.finalState.questionChoices).toEqual({})
    expect(result.finalState.working).toBe(false)
  })

  it('04-mid-stream-abort-and-reconnect-replay: converges between full disconnect/reconnect run and fresh reconnect attach', async () => {
    const hostLines = hostLinesFor('04-mid-stream-abort-and-reconnect-replay.ndjson')
    const fullRun = await replayHostLines(hostLines)
    expect(fullRun.socketCount).toBe(2)

    // Pre-disconnect busy new_session error landed as an error notice.
    expect(fullRun.finalState.notices.map(n => ({ level: n.level, message: n.message }))).toEqual([
      { level: 'error', message: 'A run is active; stop it first' },
    ])

    // Reconnect segment starts right after `bye`.
    const byeIdx = hostLines.findIndex(item => item.frame.t === 'bye')
    expect(byeIdx).toBeGreaterThan(0)
    const reconnectOnlyLines = hostLines.slice(byeIdx + 1)
    const freshAttach = await replayHostLines(reconnectOnlyLines)
    expect(freshAttach.socketCount).toBe(1)

    // Right before the final `new_session` empty snapshot, both tabs hold identical transcript and live state.
    const fullBeforeReset = fullRun.trajectory[fullRun.trajectory.length - 2]!.state
    const attachBeforeReset = freshAttach.trajectory[freshAttach.trajectory.length - 2]!.state

    expect(attachBeforeReset.entries).toEqual(fullBeforeReset.entries)
    expect(attachBeforeReset.entries.map(e => e.id)).toEqual(['rec-04:0', 'rec-04:1', 'rec-04:2'])
    expect(attachBeforeReset.stream).toBeNull()
    expect(fullBeforeReset.stream).toBeNull()
    expect(attachBeforeReset.activeTools).toEqual([])
    expect(fullBeforeReset.activeTools).toEqual([])
    expect(attachBeforeReset.questions).toBeNull()
    expect(fullBeforeReset.questions).toBeNull()
    expect(attachBeforeReset.working).toBe(false)
    expect(fullBeforeReset.working).toBe(false)

    // After the final `new_session` empty snapshot, both tabs clear the transcript identically.
    expect(freshAttach.finalState.entries).toEqual([])
    expect(fullRun.finalState.entries).toEqual([])
    expect(freshAttach.finalState.working).toBe(false)
    expect(fullRun.finalState.working).toBe(false)
  })
})
