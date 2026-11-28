import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { PlanReviewCard } from '@/components/agent/plan-review-card'
import { approvedPlan, cards, proposedPlan } from '@/components/agent/__fixtures__/agent'

describe('PlanReviewCard', () => {
  it('renders proposed plan with service, algorithms, and KPIs', () => {
    render(<PlanReviewCard plan={proposedPlan} cards={cards} />)

    expect(screen.getByText('Experiment plan')).toBeInTheDocument()
    expect(screen.getByText('Awaiting approval')).toBeInTheDocument()
    expect(screen.getByText('optimisation')).toBeInTheDocument()
    expect(screen.getByText('milp_highs')).toBeInTheDocument()
  })

  it('Approve calls the approve handler once when every input is usable', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    const usable = cards.map(c => ({ ...c, status: 'confirmed' as const, error: null }))
    render(<PlanReviewCard plan={proposedPlan} cards={usable} onApprove={onApprove} />)

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(onApprove).toHaveBeenCalledTimes(1)
  })

  it('blocks Approve and names the fields while an input is invalid or unavailable', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    render(<PlanReviewCard plan={proposedPlan} cards={cards} onApprove={onApprove} />)

    const approve = screen.getByRole('button', { name: 'Approve' })
    expect(approve).toBeDisabled()
    expect(approve).toHaveAccessibleDescription('Fix price_signal, comfort_band_c')
    await user.click(approve)
    expect(onApprove).not.toHaveBeenCalled()
  })

  it('offers no action when approval is unavailable', () => {
    render(<PlanReviewCard plan={proposedPlan} cards={cards} />)
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it('renders "Plan approved" without an Approve action once approved', () => {
    render(<PlanReviewCard plan={approvedPlan} cards={cards} onApprove={vi.fn()} />)

    expect(screen.getByText('Plan approved')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })
})
