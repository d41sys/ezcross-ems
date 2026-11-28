import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import type { DateRange } from 'react-day-picker'
import { expect, userEvent, within } from 'storybook/test'
import { Calendar, DatePicker, DateRangePicker, TimePicker } from './date-picker'
import { Text } from './text'

const meta: Meta<typeof DatePicker> = {
  title: 'Components/DatePicker',
  component: DatePicker,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof DatePicker>

export const SingleDatePicker: Story = {
  render: () => {
    const [selected, setSelected] = useState<Date | undefined>(new Date(2026, 3, 22))
    return (
      <div className="flex flex-col gap-2 w-80 p-4">
        <Text variant="eyebrow">Scenario Dispatch Date</Text>
        <DatePicker value={selected} onChange={setSelected} />
      </div>
    )
  },
}

export const DateRangeSelection: Story = {
  render: () => {
    const [range, setRange] = useState<DateRange | undefined>({
      from: new Date(2026, 3, 20),
      to: new Date(2026, 3, 26),
    })
    return (
      <div className="flex flex-col gap-2 w-80 p-4">
        <Text variant="eyebrow">7-Day Forecast Window</Text>
        <DateRangePicker value={range} onChange={setRange} />
      </div>
    )
  },
}

export const InlineCalendar: Story = {
  render: () => {
    const [selected, setSelected] = useState<Date | undefined>(new Date(2026, 3, 22))
    return (
      <div className="flex flex-col items-center gap-3 p-4">
        <Text variant="eyebrow">Embedded Dispatch Calendar</Text>
        <div className="rounded-lg border border-(--border-subtle) bg-popover p-2 shadow-(--shadow-sm)">
          <Calendar
            mode="single"
            selected={selected}
            onSelect={setSelected}
          />
        </div>
      </div>
    )
  },
}

/** Hour and minute columns in a popover; picking a minute closes it. Off-grid minutes stay listed. */
export const TimeSelection: Story = {
  render: () => {
    const [time, setTime] = useState('09:30')
    return (
      <div className="flex w-40 flex-col gap-2 p-4">
        <Text variant="eyebrow">First run</Text>
        <TimePicker aria-invalid={false} value={time} onChange={setTime} />
        <Text size="xs" tone="muted" data-testid="time-value">
          {time}
        </Text>
      </div>
    )
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(canvas.getByRole('button', { name: /09:30/ }))
    await userEvent.click(await body.findByRole('button', { name: '14' }))
    await expect(canvas.getByTestId('time-value')).toHaveTextContent('14:30')
    await userEvent.click(await body.findByRole('button', { name: '45' }))
    await expect(canvas.getByTestId('time-value')).toHaveTextContent('14:45')
  },
}
