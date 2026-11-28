import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ComparisonKpiTable } from '@/components/charts/comparison-kpi-table'

const COLUMNS = [
  { id: 'rule_based', label: 'Rule-based' },
  { id: 'milp', label: 'MILP' },
  { id: 'mpc', label: 'Rolling MPC' },
]

function bestFlags(rowName: RegExp) {
  const row = screen.getByRole('row', { name: rowName })
  return within(row).getAllByRole('cell').map((cell) => cell.getAttribute('data-best'))
}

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
})
