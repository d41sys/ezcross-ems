import { describe, expect, it } from 'vitest'
import type { ActiveTool, AgentEntry, AssistantMessage, ToolCallContent, ToolResultMessage } from '@/lib/agent/frames'
import {
  TAIL_LOCK_PX,
  TRANSCRIPT_WINDOW,
  collectCommittedToolIds,
  collectTailTools,
  collectToolResults,
  collectUnpairedToolResults,
  earlierWindowStart,
  followTranscriptTail,
  isNearBottom,
  pairToolCall,
  shouldShowJumpToLatest,
  sliceTranscriptWindow,
  transcriptWindowStart,
  updateTranscriptTailLock,
} from '@/lib/agent/transcript'

const toolCall = (id: string, name = 'dataset_inspect'): ToolCallContent => ({
  type: 'toolCall',
  id,
  name,
  arguments: { workspace_id: 4 },
})

const assistantEntry = (id: string, content: AssistantMessage['content']): AgentEntry => ({
  type: 'message',
  id,
  message: {
    role: 'assistant',
    id,
    content,
    timestamp: 0,
  },
})

const resultEntry = (id: string, toolCallId: string, toolName = 'dataset_inspect'): AgentEntry => ({
  type: 'message',
  id,
  message: {
    role: 'toolResult',
    id,
    toolCallId,
    toolName,
    content: [{ type: 'text', text: 'ok' }],
    isError: false,
    timestamp: 1,
  } satisfies ToolResultMessage,
})

describe('transcript windowing', () => {
  it('keeps the last 100 entries when following the tail', () => {
    expect(TRANSCRIPT_WINDOW).toBe(100)
    expect(transcriptWindowStart(250, null)).toBe(150)
    expect(transcriptWindowStart(80, null)).toBe(0)
    expect(sliceTranscriptWindow(['a', 'b', 'c', 'd'], 2)).toEqual(['c', 'd'])
  })

  it('pins the start while reading history and loads earlier windows of 100', () => {
    expect(transcriptWindowStart(250, 50)).toBe(50)
    // Pin past the tail start is clamped down so the window still covers the tail.
    expect(transcriptWindowStart(250, 200)).toBe(150)
    expect(earlierWindowStart(150)).toBe(50)
    expect(earlierWindowStart(40)).toBe(0)
  })
})

describe('transcript tail lock', () => {
  it('locks within 40px of the bottom', () => {
    expect(TAIL_LOCK_PX).toBe(40)
    expect(isNearBottom({ scrollHeight: 1000, scrollTop: 960, clientHeight: 40 })).toBe(true)
    expect(isNearBottom({ scrollHeight: 1000, scrollTop: 900, clientHeight: 40 })).toBe(false)

    const lock = { current: false }
    updateTranscriptTailLock({ scrollHeight: 500, scrollTop: 460, clientHeight: 40 }, lock)
    expect(lock.current).toBe(true)
    updateTranscriptTailLock({ scrollHeight: 500, scrollTop: 100, clientHeight: 40 }, lock)
    expect(lock.current).toBe(false)
  })

  it('followTranscriptTail scrolls only while locked, and force re-arms', () => {
    const el = { scrollTop: 0, scrollHeight: 800 }
    const lock = { current: false }
    followTranscriptTail(el, lock)
    expect(el.scrollTop).toBe(0)
    followTranscriptTail(el, lock, true)
    expect(lock.current).toBe(true)
    expect(el.scrollTop).toBe(800)
  })

  it('shouldShowJumpToLatest only when unlocked and the tail advanced', () => {
    expect(
      shouldShowJumpToLatest({
        following: true,
        entryCount: 10,
        baselineEntryCount: 5,
        hasStream: false,
        baselineHadStream: false,
      }),
    ).toBe(false)
    expect(
      shouldShowJumpToLatest({
        following: false,
        entryCount: 10,
        baselineEntryCount: 5,
        hasStream: false,
        baselineHadStream: false,
      }),
    ).toBe(true)
    expect(
      shouldShowJumpToLatest({
        following: false,
        entryCount: 5,
        baselineEntryCount: 5,
        hasStream: true,
        baselineHadStream: false,
      }),
    ).toBe(true)
    expect(
      shouldShowJumpToLatest({
        following: false,
        entryCount: 5,
        baselineEntryCount: 5,
        hasStream: false,
        baselineHadStream: false,
      }),
    ).toBe(false)
  })
})

describe('tool pairing', () => {
  it('maps toolResult entries by toolCallId', () => {
    const entries = [
      assistantEntry('a1', [{ type: 'text', text: 'hi' }, toolCall('call_1')]),
      resultEntry('r1', 'call_1'),
      resultEntry('r2', 'call_2', 'run_experiment'),
    ]
    const results = collectToolResults(entries)
    expect(results.get('call_1')?.toolName).toBe('dataset_inspect')
    expect(results.get('call_2')?.toolName).toBe('run_experiment')
    expect(collectCommittedToolIds(entries)).toEqual(new Set(['call_1']))
  })

  it('pairToolCall prefers active args and marks running without a result', () => {
    const block = toolCall('call_9')
    const active: ActiveTool = {
      toolCallId: 'call_9',
      toolName: 'dataset_inspect',
      args: { workspace_id: 9 },
      startedAt: 1,
    }
    const activeMap = new Map([['call_9', active]])
    const paired = pairToolCall(block, new Map(), activeMap)
    expect(paired.running).toBe(true)
    expect(paired.args).toEqual({ workspace_id: 9 })
    expect(paired.result).toBeUndefined()

    const result: ToolResultMessage = {
      role: 'toolResult',
      toolCallId: 'call_9',
      toolName: 'dataset_inspect',
      content: [],
      isError: false,
      timestamp: 2,
    }
    const done = pairToolCall(block, new Map([['call_9', result]]), activeMap)
    expect(done.running).toBe(false)
    expect(done.result).toBe(result)
  })

  it('collectTailTools skips tools already in committed rows or the stream ghost', () => {
    const active = new Map<string, ActiveTool>([
      ['c1', { toolCallId: 'c1', toolName: 'a', args: {}, startedAt: 1 }],
      ['c2', { toolCallId: 'c2', toolName: 'b', args: {}, startedAt: 1 }],
      ['c3', { toolCallId: 'c3', toolName: 'c', args: {}, startedAt: 1 }],
    ])
    const committed = new Set(['c1'])
    const stream: AssistantMessage = {
      role: 'assistant',
      content: [toolCall('c2')],
      timestamp: 0,
    }
    expect(collectTailTools(active, committed, stream).map(t => t.toolCallId)).toEqual(['c3'])
  })

  it('collectUnpairedToolResults returns results without a matching toolCall', () => {
    const entries = [
      assistantEntry('a1', [{ type: 'text', text: 'hi' }, toolCall('call_1')]),
      resultEntry('r1', 'call_1'),
      resultEntry('r2', 'call_orphan', 'run_experiment'),
    ]
    const committed = collectCommittedToolIds(entries)
    expect(collectUnpairedToolResults(entries, committed).map(r => r.toolCallId)).toEqual(['call_orphan'])
  })
})
