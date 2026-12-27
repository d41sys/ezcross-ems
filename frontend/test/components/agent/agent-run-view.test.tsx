import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { fadeTail, renderAgentMarkdown } from '@/components/agent/agent-markdown'
import { AgentTranscript } from '@/components/agent/agent-transcript'
import { forecastResults } from '@/components/agent/tool-render/forecast-result'
import { groupTranscript, runOpener } from '@/lib/agent/transcript'
import type { AgentEntry, ToolCallContent, ToolResultMessage } from '@/lib/agent/frames'

const FIXTURES = JSON.parse(
  readFileSync(resolve(process.cwd(), '../harness/packages/ezc-harness/test/fixtures/pipeline-envelopes.json'), 'utf8'),
) as Record<string, { args: Record<string, unknown>; envelope: { outcome: string; data: Record<string, unknown> } }>

const call = (id: string, name: string, args: Record<string, unknown>): ToolCallContent => ({ type: 'toolCall', id, name, arguments: args })
const result = (id: string, toolName: string, details: unknown, isError = false): ToolResultMessage => ({
  role: 'toolResult',
  id: `r-${id}`,
  toolCallId: id,
  toolName,
  content: [{ type: 'text', text: isError ? 'No such dataset.' : 'ok' }],
  details,
  isError,
  timestamp: 2_000,
})
const entry = (message: AgentEntry extends infer E ? (E extends { type: 'message'; message: infer M } ? M : never) : never): AgentEntry => ({
  type: 'message',
  id: message.id!,
  message,
})

const idle = { stream: null, streamDone: false, activeTools: new Map(), reasoningSummaries: new Map() }
const steps: AgentEntry[] = [
  entry({ role: 'user', id: 'u1', content: 'How good is my forecast?', timestamp: 1_000 }),
  entry({
    role: 'assistant',
    id: 'a1',
    content: [
      { type: 'text', text: 'Checking the runs.' },
      call('c1', 'dataset_inspect', { workspace_id: 4 }),
      call('c2', 'forecast_pipeline', FIXTURES.better!.args),
    ],
    stopReason: 'toolUse',
    timestamp: 2_000,
  }),
  entry(result('c1', 'dataset_inspect', { error: 'No such dataset.' }, true)),
  entry(result('c2', 'forecast_pipeline', FIXTURES.better!.envelope)),
]
const answer = entry({ role: 'assistant', id: 'a2', content: [{ type: 'text', text: 'It beats the nomination.' }], stopReason: 'stop', timestamp: 10_000 })

describe('a run in the transcript', () => {
  it('keeps its steps open while it works and folds them under one line once it has answered', async () => {
    const user = userEvent.setup()
    const { rerender } = render(<AgentTranscript {...idle} entries={steps} working />)
    expect(screen.getByText('Checking the runs.')).toBeVisible()
    expect(screen.queryByRole('button', { name: /Worked for/ })).toBeNull()

    rerender(<AgentTranscript {...idle} entries={[...steps, answer]} working={false} />)
    const header = screen.getByRole('button', { name: 'Worked for 9s · 2 steps · 1 failed' })
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByText('It beats the nomination.')).toBeInTheDocument()

    await user.click(header)
    expect(header).toHaveAttribute('aria-expanded', 'true')
  })

  it('shows a finished forecast as a card with its own numbers and a link to the run', () => {
    render(<AgentTranscript {...idle} entries={[...steps, answer]} working={false} />)
    const card = screen.getByRole('region', { name: 'Forecast run 900' })
    expect(card).toHaveTextContent('4,180.4')
    expect(card).toHaveTextContent('7.5% lower than Nominatie')
    expect(card).toHaveTextContent('40 h ahead · 720 rows scored')
    expect(screen.getByRole('link', { name: 'Open run #900' })).toHaveAttribute('href', '/forecasting/7/result/900')
  })
})

describe('groupTranscript', () => {
  it('keeps the id and the duration of a run whose message is outside the window', () => {
    const all = [...steps, answer]
    const run = groupTranscript(all).at(-1)
    const cut = groupTranscript(all.slice(2), runOpener(all, 2)).at(-1)
    expect(run).toMatchObject({ kind: 'run', id: 'run-u1', durationS: 9 })
    expect(cut).toMatchObject({ kind: 'run', id: 'run-u1', durationS: 9 })
  })
})

describe('forecastResults', () => {
  const read = (calls: ToolCallContent[], ...results: ToolResultMessage[]) => forecastResults(calls, new Map(results.map(r => [r.toolCallId, r])))

  it('reads only the newest run of a task, and only when it has finished', () => {
    const run = FIXTURES.better!.envelope.data
    const calls = [call('c1', 'get_runs', { task_id: 7 })]
    expect(read(calls, result('c1', 'get_runs', { outcome: 'ok', data: [{ ...run, experiment_id: 901 }, run] })).map(r => r.experimentId)).toEqual([901])
    expect(read(calls, result('c1', 'get_runs', { outcome: 'ok', data: [{ ...run, status: 'running' }, run] }))).toEqual([])
    expect(read(calls, result('c1', 'get_runs', { outcome: 'ok', data: [] }))).toEqual([])
  })

  it('shows a run once when two tools report it, and leaves out failed calls', () => {
    const { args, envelope } = FIXTURES.better!
    const calls = [call('c1', 'forecast_pipeline', args), call('c2', 'get_runs', { task_id: 7 }), call('c3', 'forecast_pipeline', args)]
    const found = read(
      calls,
      result('c1', 'forecast_pipeline', envelope),
      result('c2', 'get_runs', { outcome: 'ok', data: [envelope.data] }),
      result('c3', 'forecast_pipeline', envelope, true),
    )
    expect(found).toHaveLength(1)
    expect(found[0]).toMatchObject({ experimentId: 900, taskId: 7, mae: 4180.4, deltaPct: -7.5, verdict: 'better' })
  })
})

describe('fadeTail', () => {
  const plain = (html: string) => new DOMParser().parseFromString(html, 'text/html').body.textContent

  it('keeps every character and the markup, and touches nothing before the tail', () => {
    const html = renderAgentMarkdown('A **bold** start &amp; a [link](https://example.com/a?b=1&c=2) with a tail of words')
    const faded = fadeTail(html, { open: 16, head: 0, edge: 28 })
    expect(plain(faded)).toBe(plain(html))
    expect(faded).toContain('<strong>bold</strong>')
    expect(faded).toContain('href="https://example.com/a?b=1&amp;c=2"')
    expect(faded).not.toBe(html)
  })

  it('leaves settled text as it is', () => {
    const html = renderAgentMarkdown('Done.')
    expect(fadeTail(html, { open: 0, head: 0, edge: 28 })).toBe(html)
  })
})
