import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import {
  ComparisonKpiTable,
  computeBaselineDelta,
} from '@/components/charts/comparison-kpi-table'

const COLUMNS = [
  { id: 'rule_based', label: 'Rule-based' },
  { id: 'milp', label: 'MILP' },
  { id: 'mpc', label: 'Rolling MPC' },
]

function bestFlags(rowName: RegExp) {
  const row = screen.getByRole('row', { name: rowName })
  return within(row).getAllByRole('cell').map((cell) => cell.getAttribute('data-best'))
}

describe('computeBaselineDelta', () => {
  it('computes signed absolute and percentage deltas in lower-is-better direction', () => {
    const improved = computeBaselineDelta(105, 120, 'lower', 'kWh')
    expect(improved).toEqual({
      absDiff: -15,
      pctDiff: -12.5,
      tone: 'success',
      formatted: '−15.0 (−12.5%)',
    })

    const worse = computeBaselineDelta(132, 120, 'lower', 'kWh')
    expect(worse).toEqual({
      absDiff: 12,
      pctDiff: 10,
      tone: 'danger',
      formatted: '+12.0 (+10.0%)',
    })
  })

  it('computes signed deltas in higher-is-better direction and formats percentage units as pp', () => {
    const improvedPct = computeBaselineDelta(41, 34, 'higher', '%')
    expect(improvedPct?.tone).toBe('success')
    expect(improvedPct?.formatted).toBe('+7.0 pp')

    const worsePct = computeBaselineDelta(30.8, 34, 'higher', '%')
    expect(worsePct?.tone).toBe('danger')
    expect(worsePct?.formatted).toBe('−3.2 pp')
  })

  it('guards zero baseline against Infinity/NaN and handles equal/null/non-finite inputs', () => {
    const zeroBaseDiff = computeBaselineDelta(10, 0, 'higher', 'kWh')
    expect(zeroBaseDiff).toEqual({
      absDiff: 10,
      pctDiff: null,
      tone: 'success',
      formatted: '+10.0',
    })
    expect(zeroBaseDiff?.formatted).not.toMatch(/Infinity|NaN/)

    const zeroBoth = computeBaselineDelta(0, 0, 'lower', 'kWh')
    expect(zeroBoth).toEqual({
      absDiff: 0,
      pctDiff: null,
      tone: 'neutral',
      formatted: '0',
    })

    const equalNonZero = computeBaselineDelta(50, 50, 'lower', 'kWh')
    expect(equalNonZero).toEqual({
      absDiff: 0,
      pctDiff: 0,
      tone: 'neutral',
      formatted: '0',
    })

    expect(computeBaselineDelta(null, 100, 'lower', 'kWh')).toBeNull()
    expect(computeBaselineDelta(100, null, 'lower', 'kWh')).toBeNull()
    expect(computeBaselineDelta(Number.NaN, 100, 'lower', 'kWh')).toBeNull()
    expect(computeBaselineDelta(100, Number.POSITIVE_INFINITY, 'lower', 'kWh')).toBeNull()
  })
})

describe('ComparisonKpiTable', () => {
  it('highlights the best value per row in the direction the KPI improves', () => {
    render(
      <ComparisonKpiTable
        columns={COLUMNS}
        rows={[
          { key: 'import_kwh', label: 'Grid import', better: 'lower', values: [120, 105, 110] },
          { key: 'self_suff_pct', label: 'Self-sufficiency', better: 'higher', values: [34, 41, 39] },
        ]}
      />,
    )

    expect(bestFlags(/Grid import/)).toEqual(['false', 'true', 'false'])
    expect(bestFlags(/Self-sufficiency/)).toEqual(['false', 'true', 'false'])
  })

  it('shows missing results as a dash and never marks them best', () => {
    render(
      <ComparisonKpiTable
        columns={COLUMNS}
        rows={[{ key: 'peak_kw', label: 'Peak demand', better: 'lower', values: [80, 75, null] }]}
      />,
    )

    const cells = within(screen.getByRole('row', { name: /Peak demand/ })).getAllByRole('cell')
    expect(cells[2]).toHaveTextContent('—')
    expect(bestFlags(/Peak demand/)).toEqual(['false', 'true', 'false'])
  })

  it('renders baseline badge, per-cell Δ sub-values, and invokes onSelectBaseline when switching baseline', () => {
    const onSelectBaseline = vi.fn()
    render(
      <ComparisonKpiTable
        columns={COLUMNS}
        baselineColumnIndex={0}
        onSelectBaseline={onSelectBaseline}
        rows={[
          { key: 'import_kwh', label: 'Grid import', unit: 'kWh', better: 'lower', values: [120, 105, 120] },
          { key: 'self_suff_pct', label: 'Self-sufficiency', unit: '%', better: 'higher', values: [34, 41, 30.8] },
        ]}
      />,
    )

    expect(screen.getByText('Baseline')).toBeInTheDocument()
    expect(screen.queryByTestId('kpi-delta-import_kwh-rule_based')).not.toBeInTheDocument()
    expect(screen.getByTestId('kpi-delta-import_kwh-milp')).toHaveTextContent('Δ −15.0 (−12.5%)')
    expect(screen.getByTestId('kpi-delta-import_kwh-mpc')).toHaveTextContent('Δ 0')
    expect(screen.getByTestId('kpi-delta-self_suff_pct-milp')).toHaveTextContent('Δ +7.0 pp')
    expect(screen.getByTestId('kpi-delta-self_suff_pct-mpc')).toHaveTextContent('Δ −3.2 pp')

    fireEvent.click(screen.getByRole('button', { name: /Set baseline: MILP/i }))
    expect(onSelectBaseline).toHaveBeenCalledWith(1)
  })
})
