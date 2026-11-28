import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { AIDecisionOverride, OverrideHistory } from '@/components/optimization/ai-decision-override'

describe('AIDecisionOverride', () => {
  it('shows AI recommendation text', () => {
    render(
      <AIDecisionOverride
        algorithmRecommendation="SAC (Deep RL)"
        simulationId={1}
        onOverride={vi.fn()}
      />
    )

    expect(screen.getByText(/AI Recommended: SAC \(Deep RL\)/)).toBeInTheDocument()
    expect(screen.getByText('Override Decision')).toBeInTheDocument()
  })

  it('shows rationale when provided', () => {
    render(
      <AIDecisionOverride
        algorithmRecommendation="MILP"
        rationale="Optimal for small problems"
        simulationId={1}
        onOverride={vi.fn()}
      />
    )

    expect(screen.getByText('Optimal for small problems')).toBeInTheDocument()
  })

  it('does not crash without rationale', () => {
    render(
      <AIDecisionOverride
        algorithmRecommendation="SAC"
        simulationId={1}
        onOverride={vi.fn()}
      />
    )

    expect(screen.getByText(/AI Recommended: SAC/)).toBeInTheDocument()
  })
})

describe('OverrideHistory', () => {
  it('renders nothing when overrides is empty', () => {
    const { container } = render(<OverrideHistory overrides={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('renders override history items', () => {
    const overrides = [
      {
        id: 1,
        timestamp: '2026-07-22T10:00:00Z',
        userName: 'admin@digires.eu',
        originalRecommendation: 'SAC',
        reason: 'Domain expertise suggests MILP is better for this scenario.',
      },
      {
        id: 2,
        timestamp: '2026-07-22T14:30:00Z',
        userName: 'operator@digires.eu',
        originalRecommendation: 'MILP',
        reason: 'Need faster inference for real-time control.',
      },
    ]

    render(<OverrideHistory overrides={overrides} />)

    expect(screen.getByText('Override History')).toBeInTheDocument()
    expect(screen.getByText('admin@digires.eu')).toBeInTheDocument()
    expect(screen.getByText('operator@digires.eu')).toBeInTheDocument()
    expect(screen.getByText(/Overrode: SAC/)).toBeInTheDocument()
    expect(screen.getByText(/Overrode: MILP/)).toBeInTheDocument()
    expect(screen.getByText(/Domain expertise suggests/)).toBeInTheDocument()
    expect(screen.getByText(/Need faster inference/)).toBeInTheDocument()
  })
})
