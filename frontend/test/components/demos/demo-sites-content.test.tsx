import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { DemoSitesContent } from '@/components/demos/demo-sites-content'
import { demoSites } from '@/components/demos/__fixtures__/demo-sites'
import type * as ApiModule from '@/lib/api'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  apiFetch: vi.fn(async () => []),
}))

describe('DemoSitesContent', () => {
  it('highlights a site on the map while its card is hovered', () => {
    render(<DemoSitesContent sites={demoSites} />)
    const map = within(screen.getByRole('img', { name: 'Map of EU demo sites' }))
    const card = screen.getByRole('heading', { level: 3, name: demoSites[0].name }).closest('article')!

    expect(map.queryByText(demoSites[0].name)).not.toBeInTheDocument()

    fireEvent.mouseEnter(card)
    expect(map.getByText(demoSites[0].name)).toBeInTheDocument()

    fireEvent.mouseLeave(card)
    expect(map.queryByText(demoSites[0].name)).not.toBeInTheDocument()
  })

  it('filters the site grid by country', () => {
    render(<DemoSitesContent sites={demoSites} />)
    fireEvent.click(screen.getByRole('radio', { name: /sweden/i }))

    const swedish = demoSites.filter((s) => s.country === 'SE')
    expect(screen.getAllByRole('article')).toHaveLength(swedish.length)
  })
})
