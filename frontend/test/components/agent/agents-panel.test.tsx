import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentsPanel } from '@/components/agent/agents-panel'
import type { AgentEvent } from '@/types/agent'
import type { SpecialistSnapshot } from '@/lib/agent/frames'

const SPECIALIST_EVENTS: AgentEvent[] = [
  { sequence: 1, event_type: 'specialist_running', payload: { task_name: 'env_validate', purpose: 'Check environment' } },
  { sequence: 2, event_type: 'specialist_completed', payload: { task_name: 'env_validate', summary: 'Environment valid', finished_at: '2026-05-14T00:01:00Z' } },
  { sequence: 3, event_type: 'specialist_running', payload: { task_name: 'model_select', purpose: 'Select model' } },
]

const RETRY_EVENTS: AgentEvent[] = [
  { sequence: 1, event_type: 'specialist_running', payload: { task_name: 'validate', purpose: 'Validate' } },
  { sequence: 2, event_type: 'specialist_retrying', payload: { task_name: 'validate', attempt: 2 } },
]

const FAIL_EVENTS: AgentEvent[] = [
  { sequence: 1, event_type: 'specialist_running', payload: { task_name: 'validate', purpose: 'Validate' } },
  { sequence: 2, event_type: 'specialist_failed', payload: { task_name: 'validate', error: 'Connection timeout' } },
]

const MALICIOUS_EVENTS: AgentEvent[] = [
  { sequence: 1, event_type: 'specialist_running', payload: { task_name: 'hack', purpose: 'pwn' } },
  { sequence: 2, event_type: 'specialist_completed', payload: { task_name: 'hack', reasoning: 'I should do X because Y', summary: 'Done' } },
]

const HOSTILE_SHAPE_EVENTS: AgentEvent[] = [
  { sequence: 1, event_type: 'specialist_running', payload: { task_name: 'shape', purpose: { html: '<b>x</b>' } } },
  { sequence: 2, event_type: 'specialist_completed', payload: { task_name: 'shape', summary: { nested: true } } },
  { sequence: 3, event_type: 'specialist_constructor', payload: { task_name: 'proto' } },
]

describe('AgentsPanel', () => {
  it('renders nothing when no specialist events', () => {
    const { container } = render(<AgentsPanel events={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('collapses by default and shows aggregate count', () => {
    render(<AgentsPanel events={SPECIALIST_EVENTS} />)
    expect(screen.getByText('Specialist activity')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Specialist activity: 1/2 completed' })).toBeInTheDocument()
  })

  it('expands to show entries', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={SPECIALIST_EVENTS} />)
    await user.click(screen.getByText('Specialist activity'))
    expect(screen.getByText('env_validate')).toBeInTheDocument()
    expect(screen.getByText('model_select')).toBeInTheDocument()
  })

  it('shows retry state', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={RETRY_EVENTS} />)
    await user.click(screen.getByText('Specialist activity'))
    expect(screen.getByText('retrying')).toBeInTheDocument()
  })

  it('shows failure with error', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={FAIL_EVENTS} />)
    await user.click(screen.getByText('Specialist activity'))
    expect(screen.getByText('Connection timeout')).toBeInTheDocument()
  })

  it('never renders a reasoning field from malicious fixtures', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={MALICIOUS_EVENTS} />)
    await user.click(screen.getByText('Specialist activity'))
    expect(screen.queryByText(/I should do X/)).not.toBeInTheDocument()
  })

  it('shows cancel button when tasks are active', () => {
    render(<AgentsPanel events={SPECIALIST_EVENTS} onCancel={vi.fn()} />)
    expect(screen.getByRole('button', { name: /cancel all/i })).toBeInTheDocument()
  })

  it('ignores non-string payload fields and prototype-named statuses without crashing', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={HOSTILE_SHAPE_EVENTS} />)
    await user.click(screen.getByText('Specialist activity'))
    expect(screen.getByText('shape')).toBeInTheDocument()
    expect(screen.queryByText('proto')).not.toBeInTheDocument()
  })

  it('renders from explicit agent snapshots list (omp model)', () => {
    const snapshots: SpecialistSnapshot[] = [
      { id: 'forecast_load', taskName: 'forecast_load', status: 'completed', summary: 'MAPE 6.4%' },
      { id: 'optimize_milp', taskName: 'optimize_milp', status: 'running' },
    ]
    render(<AgentsPanel agents={snapshots} defaultExpanded />)
    expect(screen.getByText('forecast_load')).toBeInTheDocument()
    expect(screen.getByText('optimize_milp')).toBeInTheDocument()
    expect(screen.getByText('MAPE 6.4%')).toBeInTheDocument()
  })

  it('opens in-drawer detail view on row click and navigates back', async () => {
    const user = userEvent.setup()
    render(<AgentsPanel events={SPECIALIST_EVENTS} defaultExpanded />)

    const row = screen.getByRole('button', { name: /view details for env_validate/i })
    await user.click(row)

    expect(screen.getByTestId('specialist-detail-view')).toBeInTheDocument()
    expect(screen.getAllByText('Environment valid')[0]).toBeInTheDocument()
    expect(screen.getByText('Check environment')).toBeInTheDocument()

    const backButton = screen.getByRole('button', { name: /back to specialists/i })
    await user.click(backButton)

    expect(screen.queryByTestId('specialist-detail-view')).not.toBeInTheDocument()
    expect(screen.getByText('env_validate')).toBeInTheDocument()
  })

  it('renders detail view with usage tokens and cost if present', () => {
    const snapshots: SpecialistSnapshot[] = [
      {
        id: 'forecast',
        taskName: 'forecast',
        status: 'completed',
        summary: 'Finished successfully',
        usage: { tokens: 4500, cost: 0.05, durationMs: 12000 },
      },
    ]
    render(<AgentsPanel agents={snapshots} defaultExpanded defaultSelectedId="forecast" />)
    expect(screen.getByTestId('specialist-detail-view')).toBeInTheDocument()
    expect(screen.getByText('4.5k')).toBeInTheDocument()
    expect(screen.getByText('$0.05')).toBeInTheDocument()
    expect(screen.getByText('Finished successfully')).toBeInTheDocument()
  })

  it('supports controlled selectedId and onSelect callback', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn()
    const snapshots: SpecialistSnapshot[] = [
      { id: 'spec_1', taskName: 'spec_1', status: 'completed' },
    ]
    render(<AgentsPanel agents={snapshots} defaultExpanded selectedId={null} onSelect={onSelect} />)

    const row = screen.getByRole('button', { name: /view details for spec_1/i })
    await user.click(row)

    expect(onSelect).toHaveBeenCalledWith('spec_1')
  })
})
