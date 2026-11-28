import { describe, it, expect } from 'vitest'
import { cohortAvailability, formatPointTime, matchesCohort } from '@/components/explanation-lab/evidence'
import { answerQuestion } from '@/components/explanation-lab/evidence-answers'
import type { ExplanationBlock } from '@/types/explanation-artifact'

function block(block_id: string, units: string, inline_payload: Record<string, unknown>, provenance: Record<string, unknown> = {}): ExplanationBlock {
  return { id: 1, artifact_id: 1, block_id, kind: block_id, method: 'test', target: 't', units, scope: 'global', inline_payload, payload_ref: null, quality: null, provenance }
}

describe('calendar cohorts', () => {
  it('classify by the row timestamp, never by the D1 display label', () => {
    // Sun 31 Aug 2025 23:00 local time — must stay a Sunday regardless of the runner timezone.
    const sunday = { t: 'D7 23:00', timestamp: '2025-08-31T23:00:00', error: 1 }
    expect(matchesCohort(sunday, 'weekend', null)).toBe(true)
    expect(matchesCohort(sunday, 'weekday', null)).toBe(false)
    expect(matchesCohort(sunday, 'summer', null)).toBe(true)
    expect(matchesCohort({ t: 'D7 23:00', error: 1 }, 'weekend', null)).toBe(false)
  })

  it('disable calendar cohorts with the reason when rows carry no dates', () => {
    const undated = [{ t: 'D1 00:00', error: 5 }, { t: 'D1 01:00', error: 1 }]
    const byId = Object.fromEntries(cohortAvailability(undated, 2).map(c => [c.id, c]))

    expect(byId.weekday.unavailable).toBe('Rows have no calendar dates — Recompute to add them')
    // High error needs no calendar: |5| > 1.5 × MAE 2.
    expect(byId.high_error).toMatchObject({ count: 1, unavailable: null })
  })

  it('disable a cohort that has no hours in the validation window', () => {
    const august = [{ timestamp: '2025-08-29T10:00:00', error: 1 }]
    const byId = Object.fromEntries(cohortAvailability(august, 1).map(c => [c.id, c]))

    expect(byId.winter).toMatchObject({ count: 0, unavailable: 'No validation hours fall in December–February' })
    expect(byId.weekday).toMatchObject({ count: 1, unavailable: null })
  })

  it('label points by date when they have one, by their label otherwise', () => {
    expect(formatPointTime({ timestamp: '2025-08-26T15:00:00' })).toBe('Tue 26 Aug, 15:00')
    expect(formatPointTime({ t: 'D2 15:00' })).toBe('D2 15:00')
  })
})

describe('evidence assistant', () => {
  const residuals = block('residuals', 'kWh', {
    series: [
      { timestamp: '2025-08-29T08:00:00', hour: 8, error: 2 },
      { timestamp: '2025-08-30T08:00:00', hour: 8, error: 10 },
    ],
    summary: { mae: 6, rmse: 7.2, mean_error: 6, max_abs_error: 10 },
    by_hour: [
      { hour: 8, mae: 6, mean_error: 6 },
      { hour: 9, mae: 3, mean_error: 1 },
    ],
    baseline: { rows: 2, model_mae: 6, baseline_mae: 8, model_rmse: 7.2, baseline_rmse: 9, mae_skill: 0.25 },
  })

  it('answers the baseline question from the paired comparison', () => {
    const answer = answerQuestion('How does it compare to the baseline?', { workload: 'forecasting', blocks: { residuals } })
    expect(answer.content).toMatch(/6\.00 kWh against 8\.00 kWh for the baseline — 25% lower error/)
    expect(answer.citations).toEqual(['residuals'])
  })

  it('says a dataset without a reference forecast cannot be compared', () => {
    const noBaseline = { ...residuals, inline_payload: { ...residuals.inline_payload, baseline: null } }
    const answer = answerQuestion('compare with baseline', { workload: 'forecasting', blocks: { residuals: noBaseline } })
    expect(answer.content).toMatch(/no reference \(baseline\) forecast column/)
  })

  it('scopes accuracy answers to the cohort that was asked about', () => {
    const answer = answerQuestion('How accurate is it on weekends?', { workload: 'forecasting', blocks: { residuals } })
    expect(answer.content).toMatch(/^Weekends \(1 steps\): MAE 10\.00 kWh/)
  })

  it('ranks the hours with the largest average miss', () => {
    const answer = answerQuestion('Which hours miss the most?', { workload: 'forecasting', blocks: { residuals } })
    expect(answer.content).toMatch(/08:00 \(6\.00 kWh\), 09:00 \(3\.00 kWh\)/)
  })

  it('never claims the optimisation breakdown reconciles without a recorded per-term sum', () => {
    const objective = block('objective_decomposition', 'EUR', { components: { import: 10 }, total: 10 })
    const answer = answerQuestion('Does the breakdown reconcile?', { workload: 'optimisation', blocks: { objective_decomposition: objective } })
    expect(answer.content).toMatch(/per-term sum was not recorded/)
  })

  it('admits when no evidence covers the question', () => {
    const answer = answerQuestion('What is the capital of France?', { workload: 'forecasting', blocks: { residuals } })
    expect(answer.citations).toEqual([])
    expect(answer.content).toMatch(/None of the computed evidence covers that question/)
  })
})
