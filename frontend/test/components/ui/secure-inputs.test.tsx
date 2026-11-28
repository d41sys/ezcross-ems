import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { OtpInput } from '@/components/ui/input-otp'

describe('OtpInput', () => {
  it('uses semantic error tokens and completes on paste', () => {
    const onComplete = vi.fn()
    render(<OtpInput length={4} error errorMessage="Invalid code" onComplete={onComplete} />)

    const first = screen.getByLabelText(/digit 1 of 4/i)
    fireEvent.paste(first, {
      clipboardData: {
        getData: () => '1234',
      },
    })

    expect(onComplete).toHaveBeenCalledWith('1234')
    expect(screen.getByRole('alert')).toHaveTextContent('Invalid code')
  })
})
