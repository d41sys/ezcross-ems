import { describe, expect, it } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { ExecutionLog, parseLogLine } from '@/components/forecasting/results/execution-log'

describe('parseLogLine', () => {
  it('splits the worker timestamp, explicit level and message', () => {
    expect(parseLogLine('[23:30:05] ERROR: Dataset file not found')).toEqual({
      time: '23:30:05',
      level: 'error',
      message: 'Dataset file not found',
    })
    expect(parseLogLine('2026-09-26T23:30:05Z WARNING fallback to baseline')).toEqual({
      time: '23:30:05',
      level: 'warn',
      message: 'fallback to baseline',
    })
  })

  it('infers the level from the message when the line has no tag', () => {
    expect(parseLogLine('[09:12:00] Loading environment data...').level).toBe('info')
    expect(parseLogLine('Training failed: CUDA out of memory').level).toBe('error')
    expect(parseLogLine('[09:14:10] Forecast completed').level).toBe('success')
  })
})

describe('ExecutionLog', () => {
  it('renders every event with its time, level and count', () => {
    render(<ExecutionLog logs={['[00:01] Step 1', '[00:02] ERROR boom']} />)
    const log = screen.getByRole('log', { name: 'Execution log' })
    expect(within(log).getByText('Step 1')).toBeInTheDocument()
    expect(within(log).getByText('00:02')).toBeInTheDocument()
    expect(within(log).getByText('ERR')).toBeInTheDocument()
    expect(within(log).getByText('boom')).toBeInTheDocument()
    expect(screen.getByText('2 events')).toBeInTheDocument()
  })

  it('says what is happening before the first event of a live run', () => {
    render(<ExecutionLog logs={[]} live emptyMessage="Queued — waiting for a worker." />)
    expect(screen.getByText('Queued — waiting for a worker.')).toBeInTheDocument()
    expect(screen.getByText('0 events')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy log' })).toBeDisabled()
  })
})
