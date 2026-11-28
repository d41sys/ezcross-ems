import { describe, it, expect } from 'vitest'
import {
  formatDate,
  formatDateTime,
  formatRelativeTime,
  formatDuration,
  formatNumber,
  formatPower,
  formatEnergy,
  formatPercent,
  formatCurrency,
} from '@/lib/formatters'

describe('formatDate', () => {
  const sample = new Date('2026-09-26T12:00:00Z')

  it('formats dates in en-GB style with day month year', () => {
    expect(formatDate(sample, 'medium')).toBe('26 Sept 2026') // or '26 Sep 2026' depending on ICU locale
    expect(formatDate(sample, 'short')).toBe('26/09/2026')
    expect(formatDate(sample, 'long')).toBe('26 September 2026')
  })

  it('handles null, undefined and invalid date gracefully', () => {
    expect(formatDate(null)).toBe('—')
    expect(formatDate(undefined)).toBe('—')
    expect(formatDate('invalid-date')).toBe('—')
  })
})

describe('formatDateTime', () => {
  const sample = new Date('2026-09-26T14:30:00Z')

  it('formats date and time together', () => {
    const formatted = formatDateTime(sample, 'short')
    expect(formatted).toContain('26/09/2026')
    expect(formatted).toContain(':')
  })

  it('handles invalid input', () => {
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('formatRelativeTime', () => {
  const base = new Date('2026-09-26T12:00:00Z').getTime()

  it('buckets relative time correctly', () => {
    expect(formatRelativeTime(base - 5_000, base)).toBe('Just now')
    expect(formatRelativeTime(base - 45_000, base)).toBe('45s ago')
    expect(formatRelativeTime(base - 5 * 60_000, base)).toBe('5m ago')
    expect(formatRelativeTime(base - 3 * 3_600_000, base)).toBe('3h ago')
    expect(formatRelativeTime(base - 4 * 86_400_000, base)).toBe('4d ago')
    expect(formatRelativeTime(base - 60 * 86_400_000, base)).toBe('2mo ago')
    expect(formatRelativeTime(base - 400 * 86_400_000, base)).toBe('1y ago')
  })

  it('handles future or null gracefully', () => {
    expect(formatRelativeTime(base + 5000, base)).toBe('Just now')
    expect(formatRelativeTime(null)).toBe('—')
  })
})

describe('formatDuration', () => {
  it('formats seconds, minutes, and hours', () => {
    expect(formatDuration(0)).toBe('0s')
    expect(formatDuration(42)).toBe('42s')
    expect(formatDuration(60)).toBe('1m')
    expect(formatDuration(75)).toBe('1m 15s')
    expect(formatDuration(3600)).toBe('1h 00m')
    expect(formatDuration(3900)).toBe('1h 05m')
  })

  it('shows sub-second durations in milliseconds instead of rounding to 0s', () => {
    expect(formatDuration(0.214)).toBe('214 ms')
    expect(formatDuration(0.0004)).toBe('1 ms')
    expect(formatDuration(7325)).toBe('2h 02m')
  })

  it('handles null and undefined', () => {
    expect(formatDuration(null)).toBe('—')
    expect(formatDuration(undefined)).toBe('—')
    expect(formatDuration(-10)).toBe('0s')
  })
})

describe('formatPower (auto units switch W / kW / MW)', () => {
  it('switches between W, kW, and MW based on magnitude', () => {
    expect(formatPower(0)).toBe('0 kW')
    expect(formatPower(0.5)).toBe('500 W')
    expect(formatPower(0.025)).toBe('25 W')
    expect(formatPower(50)).toBe('50.0 kW')
    expect(formatPower(250)).toBe('250 kW')
    expect(formatPower(1500)).toBe('1.50 MW')
    expect(formatPower(25000)).toBe('25.0 MW')
  })

  it('handles null and NaN', () => {
    expect(formatPower(null)).toBe('—')
    expect(formatPower(NaN)).toBe('—')
  })
})

describe('formatEnergy (auto units switch kWh / MWh / GWh)', () => {
  it('switches between kWh, MWh, and GWh based on magnitude', () => {
    expect(formatEnergy(0)).toBe('0 kWh')
    expect(formatEnergy(500)).toBe('500 kWh')
    expect(formatEnergy(2500)).toBe('2.50 MWh')
    expect(formatEnergy(1_250_000)).toBe('1.25 GWh')
  })

  it('handles null and NaN', () => {
    expect(formatEnergy(null)).toBe('—')
  })
})

describe('formatPercent and formatCurrency', () => {
  it('formats percentages with specified digits', () => {
    expect(formatPercent(42)).toBe('42%')
    expect(formatPercent(42.567, 1)).toBe('42.6%')
    expect(formatPercent(null)).toBe('—')
  })

  it('formats currency in EUR', () => {
    const formatted = formatCurrency(1250.5)
    expect(formatted).toContain('1,250.50')
    expect(formatted).toContain('€')
    expect(formatCurrency(null)).toBe('—')
  })
})
