import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { CanvasViewToggle } from '@/components/energy-system/canvas-view-toggle'

describe('CanvasViewToggle', () => {
  it('marks the current view as selected', () => {
    render(<CanvasViewToggle view="isometric" onViewChange={vi.fn()} />)

    expect(screen.getByRole('radio', { name: 'Isometric' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Diagram' })).not.toBeChecked()
  })

  it('reports the chosen view', async () => {
    const onViewChange = vi.fn()
    render(<CanvasViewToggle view="diagram" onViewChange={onViewChange} />)

    await userEvent.click(screen.getByRole('radio', { name: 'Network' }))

    expect(onViewChange).toHaveBeenCalledExactlyOnceWith('network')
  })

  it('keeps a view selected when the current one is pressed again', async () => {
    const onViewChange = vi.fn()
    render(<CanvasViewToggle view="diagram" onViewChange={onViewChange} />)

    await userEvent.click(screen.getByRole('radio', { name: 'Diagram' }))

    expect(onViewChange).not.toHaveBeenCalled()
  })
})
