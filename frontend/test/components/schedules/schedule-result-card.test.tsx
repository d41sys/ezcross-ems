import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ScheduleResultCard } from '@/components/schedules/schedule-result-card'
import type { Schedule } from '@/lib/api/schedules'

const BASE_SCHEDULE: Schedule = {
  id: 1,
  ownerId: 1,
  name: 'Daily forecast run',
  templateConfig: { service: 'forecasting' },
  intervalSeconds: 86400,
  cronExpression: null,
  enabled: true,
  lastRunExperimentId: 42,
  nextRunAt: new Date(Date.now() + 3600_000).toISOString(),
  createdAt: '2026-08-01T00:00:00Z',
  recentRuns: [],
}

describe('ScheduleResultCard', () => {
  it('renders schedule name, status badge, interval, next run, and last run link', () => {
    render(
      <ScheduleResultCard
        schedule={BASE_SCHEDULE}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('Daily forecast run')).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
    expect(screen.getByText('Every 1 day')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Last run #42' })).toBeInTheDocument()
  })

  it('renders cron expression when configured', () => {
    const cronSchedule: Schedule = {
      ...BASE_SCHEDULE,
      intervalSeconds: null,
      cronExpression: '0 6 * * *',
      enabled: false,
    }

    render(
      <ScheduleResultCard
        schedule={cronSchedule}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('0 6 * * *')).toBeInTheDocument()
    expect(screen.getByText('Daily at 06:00')).toBeInTheDocument()
    expect(screen.getByText('Paused')).toBeInTheDocument()
  })

  it('reveals run history on demand', () => {
    render(
      <ScheduleResultCard
        schedule={{
          ...BASE_SCHEDULE,
          recentRuns: [
            { id: 1, status: 'completed', createdAt: '2026-08-02T06:00:00Z', durationSec: 90, metrics: null, errorMessage: null },
            { id: 2, status: 'failed', createdAt: '2026-08-03T06:00:00Z', durationSec: 12, metrics: null, errorMessage: 'Feed timed out' },
          ],
        }}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.queryByText('Feed timed out')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /2 runs/ }))
    expect(screen.getByText('Feed timed out')).toBeInTheDocument()
  })

  it('invokes onToggle and onDelete callbacks on click', () => {
    const onToggle = vi.fn()
    const onDelete = vi.fn()

    render(
      <ScheduleResultCard
        schedule={BASE_SCHEDULE}
        onToggle={onToggle}
        onDelete={onDelete}
      />
    )

    const pauseBtn = screen.getByRole('button', { name: 'Pause schedule' })
    fireEvent.click(pauseBtn)
    expect(onToggle).toHaveBeenCalledWith(BASE_SCHEDULE)

    const deleteBtn = screen.getByRole('button', { name: 'Delete schedule' })
    fireEvent.click(deleteBtn)
    expect(onDelete).toHaveBeenCalledWith(1)
  })
})
