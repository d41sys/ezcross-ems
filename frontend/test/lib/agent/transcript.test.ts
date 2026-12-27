import { describe, expect, it } from 'vitest'
import type { ActiveTool, AgentEntry, AssistantMessage, ToolCallContent, ToolResultMessage } from '@/lib/agent/frames'
import {
  TRANSCRIPT_WINDOW,
  collectCommittedToolIds,
  collectTailTools,
  collectToolResults,
  collectUnpairedToolResults,
  earlierWindowStart,
  pairToolCall,
  sliceTranscriptWindow,
  transcriptWindowStart,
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
