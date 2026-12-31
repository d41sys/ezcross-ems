import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ToolView } from '@/components/agent/tool-render/tool-view'

// Vitest runs from `frontend/`; the file is the one the harness test pins to the real tool output.
const FIXTURES = JSON.parse(
  readFileSync(resolve(process.cwd(), '../harness/packages/ezc-harness/test/fixtures/pipeline-envelopes.json'), 'utf8'),
) as Record<string, { args: Record<string, unknown>; envelope: { outcome: string; data: Record<string, unknown> } }>

/** Renders the open tool row for a fixture the way the drawer receives it from the wire. */
function renderCard(name: string, patch?: (envelope: Record<string, unknown>) => Record<string, unknown>) {
  const fixture = FIXTURES[name]
  const envelope = patch ? patch(structuredClone(fixture.envelope)) : fixture.envelope
  return render(
    <ToolView
      name="forecast_pipeline"
      args={fixture.args}
      result={{
        content: [{ type: 'text', text: JSON.stringify(envelope) }],
        details: envelope,
        isError: envelope.outcome === 'failed',
      }}
      defaultOpen
    />,
  )
}

describe('forecast_pipeline card: results', () => {
  it('better: verdict, both MAEs with the delta and its interval, link to the run, units caption', () => {
    renderCard('better')
    expect(screen.getByText('Better than Nominatie')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Model: 4,180.40' })).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Nominatie: 4,520.10' })).toBeInTheDocument()
    expect(screen.getByText('-339.70')).toBeInTheDocument()
    expect(screen.getByText('MAE change')).toBeInTheDocument()
    expect(screen.getByText('-7.5 %')).toBeInTheDocument()
    expect(screen.getByText('-339.70 [-561.30, -118.40]')).toBeInTheDocument()
    expect(screen.getByText('5,310.20')).toBeInTheDocument()
    expect(screen.getByText('720 scored rows · 40 h horizon · test 2025-01-01..2025-01-30 · tft')).toBeInTheDocument()
    expect(screen.getByText('values in target units')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open run #900' })).toHaveAttribute('href', '/forecasting/7/result/900')
  })

  it('better with notes: lists the info issues under the numbers', () => {
    renderCard('better_with_notes')
    expect(screen.getByText('The dataset has no nomination column, so the run is not compared with a baseline.')).toBeInTheDocument()
  })

  it('no baseline: says it cannot claim to beat the Nominatie and shows no delta or interval', () => {
    renderCard('no_baseline')
    expect(screen.getByText('No Nominatie baseline')).toBeInTheDocument()
    expect(screen.getByText('Cannot claim it beats the Nominatie.')).toBeInTheDocument()
    expect(screen.getByText('Model MAE')).toBeInTheDocument()
    expect(screen.getByText('4,180.40')).toBeInTheDocument()
    expect(screen.queryByText('ΔMAE')).not.toBeInTheDocument()
    expect(screen.queryByText(/vs Nominatie/)).not.toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('not significant: warns that the interval includes 0 although the delta is negative', () => {
    renderCard('not_significant')
    expect(screen.getByText('Not significant')).toBeInTheDocument()
    expect(screen.getByText('The interval includes 0.')).toBeInTheDocument()
    expect(screen.getByText('-80.00 [-300.00, 140.00]')).toBeInTheDocument()
  })

  it('worse: positive delta labelled worse', () => {
    renderCard('worse')
    expect(screen.getByText('Worse than Nominatie')).toBeInTheDocument()
    expect(screen.getByText('+120.50')).toBeInTheDocument()
    expect(screen.getByText('+2.7 %')).toBeInTheDocument()
  })

  it('takes the verdict from the envelope: a "better" verdict is not recomputed from the numbers', () => {
    renderCard('better', envelope => ({
      ...envelope,
      data: { ...(envelope.data as object), verdict: 'worse', mae_delta: -339.7, significant: true },
    }))
    expect(screen.getByText('Worse than Nominatie')).toBeInTheDocument()
    expect(screen.queryByText('Better than Nominatie')).not.toBeInTheDocument()
  })

  it('shows the relative change only when the tool sent it, never computing it from the MAEs', () => {
    renderCard('better', envelope => {
      const data = { ...(envelope.data as Record<string, unknown>) }
      delete data.mae_delta_pct
      return { ...envelope, data }
    })
    expect(screen.getByText('ΔMAE')).toBeInTheDocument()
    expect(screen.queryByText('MAE change')).not.toBeInTheDocument()
  })

  it('suffixes a real unit and drops the target-units caption', () => {
    renderCard('better', envelope => ({ ...envelope, units: { model_mae: 'kWh' } }))
    expect(screen.getByRole('progressbar', { name: 'Model: 4,180.40 kWh' })).toBeInTheDocument()
    expect(screen.queryByText('values in target units')).not.toBeInTheDocument()
  })

  it('hides the parts the envelope does not carry instead of failing', () => {
    renderCard('better', envelope => {
      const data = { ...(envelope.data as Record<string, unknown>) }
      for (const key of ['baseline_mae', 'mae_delta_ci95_low', 'mae_delta_ci95_high', 'metrics', 'test_range', 'scored_rows']) delete data[key]
      return { ...envelope, data }
    })
    expect(screen.getByText('Better than Nominatie')).toBeInTheDocument()
    expect(screen.getByText('Model MAE')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.queryByText(/vs Nominatie/)).not.toBeInTheDocument()
    expect(screen.getByText('40 h horizon · tft')).toBeInTheDocument()
  })
})

describe('forecast_pipeline card: refusals and failures', () => {
  it('blocked: lists each issue with severity and source, and says nothing was started', () => {
    renderCard('blocked')
    expect(screen.getByText('Nothing was started')).toBeInTheDocument()
    expect(screen.getByText('block')).toBeInTheDocument()
    expect(screen.getByText('milestone.temp.issued_late')).toBeInTheDocument()
    expect(screen.getByText('task.advanced_config.issued_covariates.temp.lead_hours')).toBeInTheDocument()
    expect(screen.getByText(/Fix the block issues/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('blocked on a confirm issue: says the user must agree first', () => {
    renderCard('blocked_confirm')
    expect(screen.getByText('confirm')).toBeInTheDocument()
    expect(screen.getByText('tft.rollout')).toBeInTheDocument()
    expect(screen.getByText(/need your OK/)).toBeInTheDocument()
    expect(screen.queryByText(/Fix the block issues/)).not.toBeInTheDocument()
  })

  it('not found: shows the HTTP status and the backend detail', () => {
    renderCard('not_found')
    expect(screen.getByText('Request refused (HTTP 404)')).toBeInTheDocument()
    expect(screen.getByText('Forecast task not found')).toBeInTheDocument()
  })

  it('refused: prints a structured detail as capped JSON', () => {
    renderCard('not_found', envelope => ({ ...envelope, outcome: 'refused', data: { status: 422, detail: [{ loc: ['body', 'task_id'], msg: 'value is not a valid integer' }] } }))
    expect(screen.getByText('Request refused (HTTP 422)')).toBeInTheDocument()
    expect(screen.getByText(/value is not a valid integer/)).toBeInTheDocument()
  })

  it.each([
    ['failed_timeout', 'Still running when the pipeline stopped waiting'],
    ['failed_queued', 'No worker picked it up'],
    ['failed_aborted', 'Aborted while waiting'],
    ['failed_polling', 'Polling failed'],
  ])('%s: titled by reason, and the started run is named', (name, title) => {
    renderCard(name)
    expect(screen.getByText(title)).toBeInTheDocument()
    expect(screen.getByText('Run #900 was started and continues on the server.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open run #900' })).toHaveAttribute('href', '/forecasting/7/result/900')
  })

  it('failed polling: keeps the polling error text', () => {
    renderCard('failed_polling')
    expect(screen.getByText('backend 500: db down')).toBeInTheDocument()
  })

  it('failed run: shows the run error and that run #900 was started', () => {
    renderCard('failed_run')
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('no module named darts')).toBeInTheDocument()
    expect(screen.getByText('Run #900 was started.')).toBeInTheDocument()
    expect(screen.queryByText(/continues on the server/)).not.toBeInTheDocument()
  })

  it('failed with only an error and no stage or reason: plain failure, no claim about a run', () => {
    renderCard('failed_run', () => ({ outcome: 'failed', data: { error: 'backend 500: boom' } }))
    expect(screen.getByText('Pipeline failed')).toBeInTheDocument()
    expect(screen.getByText('backend 500: boom')).toBeInTheDocument()
    expect(screen.queryByText(/was started/)).not.toBeInTheDocument()
  })
})

describe('forecast_pipeline card: summary and fallbacks', () => {
  it('summarises the task, the milestone and the model that ran', () => {
    renderCard('better')
    expect(screen.getByText('task #7 · M1 · tft')).toBeInTheDocument()
  })

  it('shows the requested model and the one used when the backend fell back', () => {
    renderCard('better', envelope => ({
      ...envelope,
      data: { ...(envelope.data as object), requested_model: 'tft', model_used: 'tide', fallback_reason: 'no GPU' },
    }))
    expect(screen.getByText('task #7 · M1 · tft → tide (fallback)')).toBeInTheDocument()
  })

  it('marks invalid arguments but still renders the result', () => {
    const fixture = FIXTURES.better
    render(
      <ToolView
        name="forecast_pipeline"
        args={{ task_id: 'x' }}
        result={{ content: [], details: fixture.envelope }}
        defaultOpen
      />,
    )
    expect(screen.getByText('[invalid arguments]')).toBeInTheDocument()
    expect(screen.getByText('Better than Nominatie')).toBeInTheDocument()
  })

  it('shows [invalid result] and the raw JSON when the envelope has the wrong shape', () => {
    renderCard('better', envelope => ({ ...envelope, data: { ...(envelope.data as object), mae_delta: 'a lot' } }))
    expect(screen.getByText('[invalid result]')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Result' })).toBeInTheDocument()
    expect(screen.queryByText('Better than Nominatie')).not.toBeInTheDocument()
  })

  it('ignores fields it does not know', () => {
    renderCard('better', envelope => ({ ...envelope, data: { ...(envelope.data as object), added_later: { deep: true } } }))
    expect(screen.getByText('Better than Nominatie')).toBeInTheDocument()
    expect(screen.queryByText(/added_later/)).not.toBeInTheDocument()
  })
})
