import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { genericRenderer, parseGenericDetails } from '@/components/agent/tool-render/generic'
import {
  outcomeChip,
  partialTail,
  safeStringify,
  toolOutcome,
  toolStatus,
  toolTone,
  TOOL_OUTCOMES,
} from '@/components/agent/tool-render/outcome'
import { resolveToolRenderer } from '@/components/agent/tool-render/registry'
import { ToolView } from '@/components/agent/tool-render/tool-view'
import { datasetInspectRenderer } from '@/components/agent/tool-render/tools/dataset-inspect'
import { explanationRenderer } from '@/components/agent/tool-render/tools/explanation'
import { forecastPipelineRenderer } from '@/components/agent/tool-render/tools/forecast-pipeline'
import { diffRenderer } from '@/components/agent/tool-render/tools/plan-diff'
import { runExperimentRenderer } from '@/components/agent/tool-render/tools/run-experiment'

const ok = (details: unknown) => ({ content: [], isError: false, details })

describe('resolveToolRenderer', () => {
  it('returns the registered renderer for EMS tools', () => {
    expect(resolveToolRenderer('run_experiment')).toBe(runExperimentRenderer)
    expect(resolveToolRenderer('plan_diff')).toBe(diffRenderer)
    expect(resolveToolRenderer('forecast_pipeline')).toBe(forecastPipelineRenderer)
    expect(resolveToolRenderer('dataset_inspect')).toBe(datasetInspectRenderer)
    expect(resolveToolRenderer('get_explanation_artifact')).toBe(explanationRenderer)
    expect(resolveToolRenderer('get_evidence_block')).toBe(explanationRenderer)
  })

  it('falls back to generic for unknown names, including prototype keys', () => {
    expect(resolveToolRenderer('unknown_custom_tool')).toBe(genericRenderer)
    expect(resolveToolRenderer('constructor')).toBe(genericRenderer)
  })

  it('routes any tool whose details carry a diff to the diff renderer', () => {
    expect(resolveToolRenderer('revise_plan', ok({ outcome: 'ok', data: { diff: '@@ -1 +1 @@' } }))).toBe(diffRenderer)
    expect(resolveToolRenderer('revise_plan', { ...ok({ diff: 'x' }), isError: true })).toBe(genericRenderer)
  })
})

describe('outcome mapping', () => {
  it('maps status to tone before outcome', () => {
    expect(toolStatus(true, undefined)).toBe('run')
    expect(toolStatus(false, undefined)).toBe('pending')
    expect(toolStatus(true, { content: [], isError: true })).toBe('err')
    expect(toolTone('run', undefined)).toBe('active')
    expect(toolTone('pending', undefined)).toBe('pending')
    expect(toolTone('err', 'ok')).toBe('failed')
    expect(toolTone('ok', undefined)).toBe('done')
  })

  it('maps each envelope outcome to its tone and chip', () => {
    const tones = TOOL_OUTCOMES.map(outcome => [outcome, toolTone('ok', toolOutcome(ok({ outcome })))])
    expect(Object.fromEntries(tones)).toEqual({
      ok: 'done',
      blocked: 'warning',
      infeasible: 'warning',
      not_found: 'warning',
      refused: 'warning',
      failed: 'failed',
      not_better_than_baseline: 'warning',
    })
    expect(outcomeChip('ok', 'not_better_than_baseline')).toBe('not better than baseline')
    expect(outcomeChip('ok', 'ok')).toBeNull()
    expect(outcomeChip('ok', 'failed')).toBeNull()
  })

  it('calls a refused request by its name, in saved conversations too', () => {
    const saved = (status: number) => toolOutcome(ok({ outcome: 'infeasible', data: { status, detail: 'x' } }))
    expect(outcomeChip('ok', saved(404))).toBe('not found')
    expect(outcomeChip('ok', saved(422))).toBe('request refused')
    expect(outcomeChip('ok', toolOutcome(ok({ outcome: 'infeasible', data: {} })))).toBe('infeasible')
  })

  it('ignores unknown outcomes', () => {
    expect(toolOutcome(ok({ outcome: 'great' }))).toBeUndefined()
  })
})

describe('generic renderer', () => {
  it('whitelists details fields', () => {
    const parsed = parseGenericDetails({ error: 'Tool execution failed', stderr: 'secret trace', error_code: 3 })
    expect(parsed).toEqual({})
    const kept = parseGenericDetails({ error: 'Tool execution failed', stderr: 'secret trace' })
    expect(kept).toEqual({ error: 'Tool execution failed' })
  })

  it('truncates JSON at 4 kB', () => {
    const out = safeStringify({ blob: 'x'.repeat(5000) })
    expect(out.endsWith('... (truncated)')).toBe(true)
    expect(out.length).toBeLessThan(4100)
  })

  it('keeps only the last 2 kB of a partial', () => {
    const tail = partialTail('a'.repeat(3000) + 'END')
    expect(tail.startsWith('…')).toBe(true)
    expect(tail.endsWith('END')).toBe(true)
    expect(partialTail({ content: [{ type: 'text', text: 'line' }] })).toBe('line')
  })

  it('never renders fields outside the whitelist', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <ToolView
        name="get_evidence_block"
        args={{ artifact_id: 1 }}
        result={{ content: [], isError: true, details: { error: 'Not allowed', stderr: 'secret trace' } }}
      />,
    )
    await user.click(screen.getByRole('button', { name: /tool call: get_evidence_block \(failed\)/i }))
    expect(container.textContent).toContain('Not allowed')
    expect(container.textContent).not.toContain('secret trace')
  })
})

describe('zod invalid-arg path', () => {
  it('marks wrong-typed run_experiment arguments as invalid', () => {
    const { container } = render(<ToolView name="run_experiment" args={{ service: 7 }} running />)
    expect(container.querySelector('[data-slot=tool-invalid]')?.textContent).toBe('[invalid arguments]')
  })

  it('marks malformed plan details as invalid result', async () => {
    const user = userEvent.setup()
    const { container } = render(<ToolView name="plan_propose" result={ok({ outcome: 'ok', data: { plan: { version: 'x' } } })} />)
    await user.click(screen.getByRole('button', { name: /tool call: plan_propose/i }))
    expect(container.textContent).toContain('[invalid result]')
  })

  it('renders the run summary and progress for a valid envelope', async () => {
    const user = userEvent.setup()
    const run = { id: 7, plan_id: 1, status: 'running', idempotency_key: 'k', created_at: '2026-09-22T08:20:05Z' }
    render(
      <ToolView
        name="run_experiment"
        args={{ service: 'optimisation', algorithm_ids: ['milp_highs'] }}
        result={ok({ outcome: 'ok', data: { run } })}
      />,
    )
    expect(screen.getByText(/optimisation · algos\[1\] · run #7/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: run_experiment/i }))
    expect(screen.getByRole('status', { name: 'Run 7 Running' })).toBeInTheDocument()
  })
})
