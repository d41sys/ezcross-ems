import { expect, it } from 'vitest'

import { formatInterval } from '@/components/schedules/cron-utils'

it.each([
  [60, 'Every minute'],
  [90, 'Every 90 s'],
  [5400, 'Every 90 min'],
  [3600, 'Every hour'],
  [21_600, 'Every 6 h'],
  [86_400, 'Every day'],
  [90_000, 'Every 25 h'],
  [604_800, 'Every 7 days'],
  [null, 'Not set'],
])('says an interval of %s seconds without rounding it', (seconds, words) => {
  expect(formatInterval(seconds)).toBe(words)
})
