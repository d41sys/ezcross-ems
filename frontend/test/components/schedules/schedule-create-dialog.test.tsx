import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { ScheduleCreateDialog } from '@/components/schedules/schedule-create-dialog'
import { createSchedule } from '@/lib/api/schedules'

vi.mock('@/lib/api/schedules', async (original) => ({
  ...(await original<object>()),
  createSchedule: vi.fn(),
}))

it('creates a schedule in the time zone of the browser', async () => {
  render(<ScheduleCreateDialog open token="test-token" onClose={() => {}} onCreated={() => {}} />)
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Daily load' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create schedule' }))

  // The tests run in UTC.
  await waitFor(() =>
    expect(createSchedule).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ name: 'Daily load', timezone: 'UTC' }),
      'test-token',
    ),
  )
})
