import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RunProgressCard } from '@/components/agent/run-progress-card'
import type { AgentRun } from '@/types/agent'

function makeRun(overrides: Partial<AgentRun> = {}): AgentRun {
  return {
    id: 1,
    plan_id: 1,
    status: 'queued',
    idempotency_key: 'key-1',
    created_at: '2026-05-14T00:00:00Z',
    ...overrides,
  }
}

describe('RunProgressCard', () => {
  it('shows queued status', () => {
    render(<RunProgressCard run={makeRun()} />)
    expect(screen.getByText('Queued')).toBeInTheDocument()
  })

  it('shows running status', () => {
    render(<RunProgressCard run={makeRun({ status: 'running' })} />)
    expect(screen.getByText('Running')).toBeInTheDocument()
  })

  it('shows completed status', () => {
    render(<RunProgressCard run={makeRun({ status: 'completed' })} />)
    expect(screen.getByText('Completed')).toBeInTheDocument()
  })

  it('shows failed status', () => {
    render(<RunProgressCard run={makeRun({ status: 'failed' })} />)
    expect(screen.getByText('Failed')).toBeInTheDocument()
  })

  it('shows cancel button for queued runs', () => {
    const onCancel = vi.fn()
    render(<RunProgressCard run={makeRun()} onCancel={onCancel} />)
    expect(screen.getByRole('button', { name: /cancel run/i })).toBeInTheDocument()
  })

  it('shows cancel button for running runs', () => {
    const onCancel = vi.fn()
    render(<RunProgressCard run={makeRun({ status: 'running' })} onCancel={onCancel} />)
    expect(screen.getByRole('button', { name: /cancel run/i })).toBeInTheDocument()
  })

  it('hides cancel button for completed runs', () => {
    render(<RunProgressCard run={makeRun({ status: 'completed' })} onCancel={vi.fn()} />)
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
  })

  it('calls onCancel when cancel is clicked', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    render(<RunProgressCard run={makeRun()} onCancel={onCancel} />)
    await user.click(screen.getByRole('button', { name: /cancel run/i }))
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('hides cancel button when no onCancel provided', () => {
    render(<RunProgressCard run={makeRun()} />)
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
  })

  it('shows Cancelling… and hides cancel while a running run winds down', () => {
    render(
      <RunProgressCard
        run={makeRun({ status: 'running', cancellation_requested_at: '2026-05-14T00:01:00Z' })}
        onCancel={vi.fn()}
      />,
    )
    expect(screen.getByText('Cancelling…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
  })

  it('shows cancelled status', () => {
    render(
      <RunProgressCard
        run={makeRun({ status: 'cancelled', cancellation_requested_at: '2026-05-14T00:01:00Z' })}
        onCancel={vi.fn()}
      />,
    )
    expect(screen.getByText('Cancelled')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
  })

  it('says how many child experiments stop after the current step', () => {
    const { rerender } = render(
      <RunProgressCard
        run={makeRun({ status: 'running', cancellation_requested_at: '2026-05-14T00:01:00Z', running_children: 2 })}
      />,
    )
    expect(screen.getByText('2 experiments stop after the current step')).toBeInTheDocument()
    rerender(<RunProgressCard run={makeRun({ status: 'cancelled', running_children: 1 })} />)
    expect(screen.getByText('1 experiment stops after the current step')).toBeInTheDocument()
    rerender(<RunProgressCard run={makeRun({ status: 'running', running_children: 3 })} />)
    expect(screen.queryByText(/stop after the current step/)).not.toBeInTheDocument()
  })
})
