import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { AIDecisionOverride } from '@/components/optimization/ai-decision-override'

describe('AIDecisionOverride', () => {
  const mockOnOverride = vi.fn().mockResolvedValue(undefined)

  const defaultProps = {
    algorithmRecommendation: 'MILP',
    rationale: 'High price spike detected',
    simulationId: 1,
    onOverride: mockOnOverride
  }

  it('displays AI recommendation', () => {
    render(<AIDecisionOverride {...defaultProps} />)
    expect(screen.getByText(/AI Recommended: MILP/i)).toBeInTheDocument()
  })

  it('shows rationale when provided', () => {
    render(<AIDecisionOverride {...defaultProps} />)
    // Multiple elements contain rationale text, use getAllByText
    const elements = screen.getAllByText(/High price spike detected/i)
    expect(elements.length).toBeGreaterThan(0)
  })

  it('opens override dialog when button clicked', async () => {
    render(<AIDecisionOverride {...defaultProps} />)
    const overrideButton = screen.getByRole('button', { name: /override decision/i })
    fireEvent.click(overrideButton)
    expect(await screen.findByText(/Override AI recommendation/i)).toBeInTheDocument()
  })

  it('requires reason for override', async () => {
    render(<AIDecisionOverride {...defaultProps} />)
    const overrideButton = screen.getByRole('button', { name: /override decision/i })
    fireEvent.click(overrideButton)
    
    const confirmButton = await screen.findByRole('button', { name: /confirm override/i })
    expect(confirmButton).toBeDisabled()
  })

  it('calls onOverride with reason when confirmed', async () => {
    render(<AIDecisionOverride {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /override decision/i }))
    
    const textarea = await screen.findByPlaceholderText(/Explain why you are overriding/i)
    fireEvent.change(textarea, { target: { value: 'Better local knowledge' } })
    
    const confirmButton = screen.getByRole('button', { name: /confirm override/i })
    expect(confirmButton).not.toBeDisabled()
    
    fireEvent.click(confirmButton)
    
    await waitFor(() => {
      expect(mockOnOverride).toHaveBeenCalledWith('Better local knowledge')
    })
  })
})
