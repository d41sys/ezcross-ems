import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Breadcrumb } from '@/components/layout/breadcrumb'

let mockPathname = '/dashboard'

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
}))

vi.mock('@/components/layout/header-state', () => ({
  useHeaderState: () => ({ title: undefined, parentTitle: undefined, meta: undefined }),
}))

describe('Breadcrumb', () => {
  it.each([
    ['/forecasting/new', ['Forecasting', 'New forecast']],
    ['/forecasting/12/result/34', ['Forecasting', 'Task #12', 'Run #34']],
    ['/optimization/new', ['Optimization', 'New run']],
    ['/optimization/run/7', ['Optimization', 'Results']],
  ])('labels the trail for %s', (pathname, expected) => {
    mockPathname = pathname
    render(<Breadcrumb variant="topbar" />)

    const nav = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(
      within(nav)
        .getAllByText(/./)
        .map((el) => el.textContent),
    ).toEqual(expected)
  })
})
