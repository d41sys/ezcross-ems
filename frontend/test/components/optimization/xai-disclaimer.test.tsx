import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { XAIDisclaimerBanner, InlineXAIDisclaimer } from '@/components/optimization/xai-disclaimer'

describe('XAIDisclaimerBanner', () => {
  it('renders SHAP explanation disclaimer', () => {
    render(<XAIDisclaimerBanner />)
    expect(screen.getByText(/Understanding Feature Importance/i)).toBeInTheDocument()
  })

  it('mentions correlation not causation', () => {
    render(<XAIDisclaimerBanner />)
    expect(screen.getByText(/correlation, not causation/i)).toBeInTheDocument()
  })

  it('references What-if counterfactual tool', () => {
    render(<XAIDisclaimerBanner />)
    expect(screen.getByText(/What-if/i)).toBeInTheDocument()
  })

  it('renders with compact variant', () => {
    render(<XAIDisclaimerBanner variant="compact" />)
    expect(screen.getByText(/correlation strength, not causation/i)).toBeInTheDocument()
  })

  it('contains info icon', () => {
    const { container } = render(<XAIDisclaimerBanner />)
    expect(container.querySelector('svg')).toBeInTheDocument()
  })
})

describe('InlineXAIDisclaimer', () => {
  it('renders inline disclaimer', () => {
    render(<InlineXAIDisclaimer />)
    expect(screen.getByText(/Correlation, not causation/i)).toBeInTheDocument()
  })
})
