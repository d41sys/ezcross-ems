import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StructuredInputCards } from '@/components/agent/structured-input-cards'
import type { InputCard } from '@/types/agent'

const CARDS: InputCard[] = [
  { field: 'service', value: 'forecasting', status: 'confirmed' },
  { field: 'algorithm_ids', value: ['tide'], status: 'proposed' },
  { field: 'kpi_ids', value: null, status: 'invalid', error: 'Required' },
  { field: 'objective', value: 'Forecast load', status: 'proposed' },
  { field: 'grid_limit_kw', value: 630, status: 'proposed' },
  { field: 'price_signal', value: null, status: 'unavailable' },
]

describe('StructuredInputCards', () => {
  it('renders all cards with their status', () => {
    render(<StructuredInputCards cards={CARDS} onCardUpdate={vi.fn()} />)
    expect(screen.getByText('service')).toBeInTheDocument()
    expect(screen.getByText('algorithm_ids')).toBeInTheDocument()
    expect(screen.getByText('kpi_ids')).toBeInTheDocument()
    expect(screen.getAllByText('Confirmed').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Proposed').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Invalid').length).toBeGreaterThanOrEqual(1)
  })

  it('edits fields with a known domain through a drop-down, not free text', () => {
    render(
      <StructuredInputCards
        cards={CARDS}
        fieldOptions={{ algorithm_ids: [{ value: 'tide', label: 'TiDE' }, { value: 'nhits', label: 'N-HiTS' }] }}
        onCardUpdate={vi.fn()}
      />,
    )
    expect(screen.getByRole('combobox', { name: 'Edit service' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Edit price_signal' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit algorithm_ids: TiDE' })).toHaveAttribute('aria-haspopup', 'menu')
  })

  it('commits a free-text edit on Enter', async () => {
    const user = userEvent.setup()
    const onUpdate = vi.fn()
    render(<StructuredInputCards cards={CARDS} onCardUpdate={onUpdate} />)

    await user.click(screen.getByRole('button', { name: /edit objective/i }))
    const input = screen.getByRole('textbox', { name: 'Edit objective' })
    await user.clear(input)
    await user.type(input, 'Forecast PV{Enter}')

    expect(onUpdate).toHaveBeenCalledTimes(1)
    expect(onUpdate).toHaveBeenCalledWith('objective', 'Forecast PV')
  })

  it('edits numeric fields as numbers and cancels on Escape', async () => {
    const user = userEvent.setup()
    const onUpdate = vi.fn()
    render(<StructuredInputCards cards={CARDS} onCardUpdate={onUpdate} />)

    await user.click(screen.getByRole('button', { name: /edit grid_limit_kw/i }))
    await user.keyboard('{Escape}')
    expect(onUpdate).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: /edit grid_limit_kw/i }))
    const input = screen.getByRole('spinbutton', { name: 'Edit grid_limit_kw' })
    await user.clear(input)
    await user.type(input, '700{Enter}')
    expect(onUpdate).toHaveBeenCalledWith('grid_limit_kw', 700)
  })

  it('renders empty when no cards', () => {
    const { container } = render(<StructuredInputCards cards={[]} onCardUpdate={vi.fn()} />)
    expect(container.firstChild).toBeNull()
  })
})
