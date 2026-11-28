import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Alert } from '@/components/ui/alert'

describe('Alert', () => {
  it('uses semantic state tokens and dismisses cleanly', () => {
    render(
      <Alert
        variant="warning"
        title="Check assumptions"
        description="Some demand data is missing."
        dismissible
      />,
    )

    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Check assumptions')
    expect(alert).toHaveTextContent('Some demand data is missing.')
    expect(alert.className).toContain('bg-(--warning-surface)')
    expect(alert.className).toContain('border-(--warning-border)')
    expect(alert.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    fireEvent.click(screen.getByRole('button', { name: /dismiss notification/i }))
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
