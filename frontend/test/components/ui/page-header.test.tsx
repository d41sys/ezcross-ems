import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CardStat, PageHeader } from '@/components/ui'

const STAT_TONE_CLASS = /success|warning|danger|status-|interactive-primary/

describe('PageHeader stats', () => {
  it('renders every stat with label, value, unit and sublabel in one card', () => {
    render(
      <PageHeader
        title="Dashboard"
        stats={[
          { testId: 'kpi-energy', label: 'Energy', value: '482.6', unit: 'kWh', sublabel: 'Today' },
          { testId: 'kpi-runs', label: 'Runs', value: 12, sublabel: '3 engines' },
        ]}
      />,
    )

    const energy = screen.getByTestId('kpi-energy')
    expect(energy).toHaveTextContent('Energy')
    expect(energy).toHaveTextContent('482.6')
    expect(energy).toHaveTextContent('kWh')
    expect(energy).toHaveTextContent('Today')
    expect(screen.getByTestId('kpi-runs')).toHaveTextContent(/Runs\s*12/)
    expect(screen.getByTestId('kpi-runs')).toHaveTextContent('3 engines')

    const card = energy.closest('[data-slot="page-header-stats"]')
    expect(card).not.toBeNull()
    expect(card).toContainElement(screen.getByTestId('kpi-runs'))
  })

  it('keeps the figure in ink when a stat has a tone', () => {
    render(<PageHeader title="Dashboard" stats={[{ testId: 'kpi', label: 'Failed', value: 4, tone: 'danger' }]} />)

    const value = within(screen.getByTestId('kpi')).getByText('4')
    expect(value).toHaveClass('text-(--text-default)')
    expect(value.className).not.toMatch(STAT_TONE_CLASS)
  })

  it('shows skeletons instead of figures while loading', () => {
    render(<PageHeader loading stats={[{ testId: 'kpi', label: 'Runs', value: 12 }]} />)

    expect(screen.queryByText('12')).not.toBeInTheDocument()
    expect(screen.queryByTestId('kpi')).not.toBeInTheDocument()
  })
})

describe('CardStat', () => {
  it('renders label, value, unit and sublabel', () => {
    render(<CardStat label="Battery" value="68" unit="%" sublabel="State of charge" />)

    expect(screen.getByText('Battery')).toBeInTheDocument()
    expect(screen.getByText('68')).toBeInTheDocument()
    expect(screen.getByText('%')).toBeInTheDocument()
    expect(screen.getByText('State of charge')).toBeInTheDocument()
  })

  it.each(['success', 'warning', 'danger', 'blue'] as const)('keeps the figure in ink for tone %s', (tone) => {
    render(<CardStat label="Status" value="7" tone={tone} />)

    const value = screen.getByText('7')
    expect(value).toHaveClass('text-(--text-default)')
    expect(value.className).not.toMatch(STAT_TONE_CLASS)
  })
})
