import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ExplanationPanel } from '@/components/optimization/explanation-panel'

describe('ExplanationPanel', () => {
  const defaultProps = {
    simulationId: 1,
    currentHour: 12,
  }

  it('renders the panel', () => {
    render(<ExplanationPanel {...defaultProps} />)
    // Multiple elements contain "explanation", be more specific
    expect(screen.getByText('Text Explanation')).toBeInTheDocument()
  })

  it('shows current hour', () => {
    render(<ExplanationPanel {...defaultProps} />)
    // Multiple elements contain "12", be more specific
    expect(screen.getByText(/Explain Hour 12/)).toBeInTheDocument()
  })

  it('displays generate button', () => {
    render(<ExplanationPanel {...defaultProps} />)
    expect(screen.getByRole('button', { name: /explain/i })).toBeInTheDocument()
  })

  it('shows simple/detailed toggle', () => {
    render(<ExplanationPanel {...defaultProps} />)
    expect(screen.getByText(/simple/i)).toBeInTheDocument()
    expect(screen.getByText(/detailed/i)).toBeInTheDocument()
  })
})
