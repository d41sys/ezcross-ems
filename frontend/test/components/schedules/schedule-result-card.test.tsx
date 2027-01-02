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
  timezone: 'UTC',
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
        onRunNow={() => {}}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('Daily forecast run')).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
    expect(screen.getByText('Every day')).toBeInTheDocument()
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
        onRunNow={() => {}}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('0 6 * * *')).toBeInTheDocument()
    expect(screen.getByText('Daily at 06:00')).toBeInTheDocument()
    expect(screen.getByText('Paused')).toBeInTheDocument()
    expect(screen.queryByText(/^·/)).not.toBeInTheDocument()
  })

  it('names the time zone of a time of day only when it is another one than that of the browser', () => {
    const card = (schedule: Partial<Schedule>) => (
      <ScheduleResultCard
        schedule={{ ...BASE_SCHEDULE, ...schedule }}
        onRunNow={() => {}}
        onToggle={() => {}}
      />
    )
    const daily = { intervalSeconds: null, cronExpression: '0 6 * * *' }
    // The tests run in UTC.
    const { rerender } = render(card({ ...daily, timezone: 'America/New_York' }))
    expect(screen.getByText('America/New York')).toBeInTheDocument()
    rerender(card({ timezone: 'America/New_York' }))
    expect(screen.getByText('America/New York')).toBeInTheDocument()

    rerender(card({ intervalSeconds: 3600, timezone: 'America/New_York' }))
    expect(screen.queryByText('America/New York')).not.toBeInTheDocument()
    rerender(card({ ...daily, timezone: 'UTC' }))
    expect(screen.queryByText('UTC')).not.toBeInTheDocument()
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
        onRunNow={() => {}}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.queryByText('Feed timed out')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /2 runs/ }))
    expect(screen.getByText('Feed timed out')).toBeInTheDocument()
  })

  it('lists the five most recent runs newest first, as the API orders recent_runs', () => {
    // `GET /api/v1/schedules` returns recent_runs ordered by created_at desc (newest first).
    const recentRuns = [6, 5, 4, 3, 2, 1].map((n) => ({
      id: n,
      status: 'failed',
      createdAt: `2026-08-0${n}T06:00:00Z`,
      durationSec: null,
      metrics: null,
      errorMessage: `Run ${n} failed`,
    }))
    render(
      <ScheduleResultCard
        schedule={{ ...BASE_SCHEDULE, recentRuns }}
        onRunNow={() => {}}
        onToggle={() => {}}
        onDelete={() => {}}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: /6 runs/ }))
    // The newest run is shown and the oldest of the six is the one cut off.
    expect(screen.getByText('Run 6 failed')).toBeInTheDocument()
    expect(screen.queryByText('Run 1 failed')).not.toBeInTheDocument()
    const newest = screen.getByText('Run 6 failed')
    const older = screen.getByText('Run 2 failed')
    expect(newest.compareDocumentPosition(older) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('invokes onRunNow, onToggle and onDelete callbacks on click', () => {
    const onRunNow = vi.fn()
    const onToggle = vi.fn()
    const onDelete = vi.fn()

    render(
      <ScheduleResultCard
        schedule={BASE_SCHEDULE}
        onRunNow={onRunNow}
        onToggle={onToggle}
        onDelete={onDelete}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Run now' }))
    expect(onRunNow).toHaveBeenCalledWith(BASE_SCHEDULE)

    const pauseBtn = screen.getByRole('button', { name: 'Pause schedule' })
    fireEvent.click(pauseBtn)
    expect(onToggle).toHaveBeenCalledWith(BASE_SCHEDULE)

    const deleteBtn = screen.getByRole('button', { name: 'Delete schedule' })
    fireEvent.click(deleteBtn)
    expect(onDelete).toHaveBeenCalledWith(1)
  })
})
