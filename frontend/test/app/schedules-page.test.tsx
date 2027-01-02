import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import SchedulesPage from '@/app/(dashboard)/schedules/page'
import { getSchedules, runScheduleNow, updateSchedule, type Schedule } from '@/lib/api/schedules'

vi.mock('next-auth/react', () => {
  const data = { user: { accessToken: 'test-token' } }
  return { useSession: () => ({ data }) }
})

vi.mock('@/lib/api/schedules', async (original) => ({
  ...(await original<object>()),
  getSchedules: vi.fn(),
  runScheduleNow: vi.fn(),
  updateSchedule: vi.fn(),
}))

function schedule(...statuses: string[]): Schedule {
  return {
    id: 1,
    ownerId: 1,
    name: 'Daily load',
    templateConfig: { service: 'forecasting' },
    cronExpression: '0 6 * * *',
    intervalSeconds: null,
    timezone: 'UTC',
    enabled: true,
    nextRunAt: '2026-06-02T06:00:00Z',
    lastRunExperimentId: null,
    createdAt: '2026-06-01T00:00:00Z',
    recentRuns: statuses.map((status, i) => ({
      id: 90 - i,
      status,
      createdAt: '2026-06-01T06:00:00Z',
      durationSec: null,
      metrics: null,
      errorMessage: null,
    })),
  }
}

const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
const runNow = () => screen.getByRole('button', { name: /Run now/ })

beforeEach(() => {
  vi.useFakeTimers()
  for (const mock of [getSchedules, runScheduleNow, updateSchedule]) vi.mocked(mock).mockReset()
})
afterEach(() => vi.useRealTimers())

it('shows a run that was asked for, and waits with the next one until it is over', async () => {
  vi.mocked(getSchedules).mockResolvedValueOnce([schedule()])
  render(<SchedulesPage />)
  await settle()

  vi.mocked(getSchedules).mockResolvedValueOnce([schedule('queued')])
  fireEvent.click(runNow())
  expect(runNow()).toBeDisabled()
  await settle()
  expect(runScheduleNow).toHaveBeenCalledExactlyOnceWith(1, 'test-token')
  expect(screen.getByRole('button', { name: '1 run' })).toBeInTheDocument()
  expect(runNow()).toBeDisabled()

  // One time that it can't be read does not end the waiting.
  vi.mocked(getSchedules)
    .mockRejectedValueOnce(new Error('Offline'))
    .mockResolvedValueOnce([schedule('completed')])
  await settle(5000)
  expect(runNow()).toBeDisabled()
  await settle(5000)
  expect(runNow()).toBeEnabled()
  await settle(20_000)
  expect(getSchedules).toHaveBeenCalledTimes(4)
})

it('says why a run was refused', async () => {
  vi.mocked(getSchedules).mockResolvedValue([schedule()])
  vi.mocked(runScheduleNow).mockRejectedValue(new Error('A run of this schedule is still under way.'))
  render(<SchedulesPage />)
  await settle()
  fireEvent.click(runNow())
  await settle()
  expect(screen.getByRole('alert')).toHaveTextContent('A run of this schedule is still under way.')
  expect(runNow()).toBeEnabled()
})

it('keeps the runs of a schedule that is paused, also with a list asked for before', async () => {
  vi.mocked(getSchedules).mockResolvedValueOnce([schedule('running', 'completed')])
  render(<SchedulesPage />)
  await settle()

  let answer = (_: Schedule[]) => {}
  vi.mocked(getSchedules).mockReturnValueOnce(new Promise((done) => (answer = done)))
  await settle(5000)
  vi.mocked(updateSchedule).mockResolvedValue({ ...schedule(), enabled: false })
  fireEvent.click(screen.getByRole('button', { name: 'Pause schedule' }))
  await settle()
  answer([schedule('running', 'completed')])
  await settle()
  expect(screen.getByRole('button', { name: 'Resume schedule' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '2 runs' })).toBeInTheDocument()
})
