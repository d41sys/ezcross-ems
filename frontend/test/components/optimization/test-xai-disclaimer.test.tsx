import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import {
  XAIDisclaimerBanner,
  InlineXAIDisclaimer,
  ConfidenceIntervalDisclaimer,
} from '@/components/optimization/xai-disclaimer'

describe('XAIDisclaimerBanner', () => {
  it('renders default variant with full explanation', () => {
    render(<XAIDisclaimerBanner />)
    expect(screen.getByText('Understanding feature importance')).toBeInTheDocument()
    expect(screen.getByText(/SHAP values show/)).toBeInTheDocument()
    expect(screen.getByText(/correlation, not causation/i)).toBeInTheDocument()
  })

  it('renders compact variant with brief message', () => {
    render(<XAIDisclaimerBanner variant="compact" />)
    expect(
      screen.getByText(/Feature importance indicates correlation strength/)
    ).toBeInTheDocument()
    expect(screen.queryByText('Understanding feature importance')).not.toBeInTheDocument()
  })

  it('mentions counterfactual tool in default variant', () => {
    render(<XAIDisclaimerBanner />)
    expect(screen.getByText(/What-if/)).toBeInTheDocument()
    expect(screen.getByText(/counterfactual tool/)).toBeInTheDocument()
  })
})

describe('InlineXAIDisclaimer', () => {
  it('renders inline disclaimer text', () => {
    render(<InlineXAIDisclaimer />)
    expect(screen.getByText('Correlation, not causation')).toBeInTheDocument()
  })
})

describe('ConfidenceIntervalDisclaimer', () => {
  it('shows algorithm name and default run count', () => {
    render(<ConfidenceIntervalDisclaimer algorithmName="SAC" />)
    expect(screen.getByText(/SAC is stochastic/)).toBeInTheDocument()
    expect(screen.getByText(/3 runs/)).toBeInTheDocument()
  })

  it('shows custom run count', () => {
    render(<ConfidenceIntervalDisclaimer algorithmName="PPO" runCount={5} />)
    expect(screen.getByText(/PPO is stochastic/)).toBeInTheDocument()
    expect(screen.getByText(/5 runs/)).toBeInTheDocument()
  })

  it('mentions shaded area for variance', () => {
    render(<ConfidenceIntervalDisclaimer algorithmName="QMIX" />)
    expect(screen.getByText(/Shaded area indicates variance/)).toBeInTheDocument()
  })
})
