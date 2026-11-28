import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PageScrollArea } from '@/components/ui'

describe('PageScrollArea', () => {
  it('shows the page at once, clipped to the dashboard frame radius', () => {
    render(
      <PageScrollArea>
        <h1>Experiments</h1>
      </PageScrollArea>,
    )

    const area = screen.getByTestId('dashboard-route-content')
    expect(area.className).toContain('rounded')
    // No entrance to wait for: the page is opaque on its first frame.
    expect(area).not.toHaveStyle({ opacity: '0' })
    expect(screen.getByRole('heading', { name: 'Experiments' })).toBeVisible()
  })
})
