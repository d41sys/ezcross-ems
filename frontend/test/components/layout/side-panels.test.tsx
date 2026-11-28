import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { openPanel, PanelLink, SidePanels } from '@/components/layout/side-panels'

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => window.location.pathname,
}))

vi.mock('@/components/datasets/datasets-panel', () => ({
  DatasetsPanel: () => <p>Dataset list</p>,
}))

vi.mock('@/components/docs/document-page', () => ({
  DocumentPage: ({ initialTab = 'guidance' }: { initialTab?: string }) => <p>Docs on {initialTab}</p>,
}))

describe('SidePanels', () => {
  afterEach(() => window.history.replaceState(null, '', '/'))

  it('opens the panel named in the URL and keeps the page and its other parameters', async () => {
    window.history.replaceState(null, '', '/environments/12?buildingId=3')

    openPanel('data')

    expect(window.location.pathname).toBe('/environments/12')
    expect(window.location.search).toBe('?buildingId=3&panel=data')
    render(<SidePanels />)
    expect(screen.getByRole('dialog', { name: 'Datasets' })).toBeInTheDocument()
    expect(await screen.findByText('Dataset list')).toBeInTheDocument()
  })

  it('closing removes only the panel parameters', async () => {
    window.history.replaceState(null, '', '/dashboard?buildingId=3&panel=docs&tab=compliance')
    render(<SidePanels />)
    expect(await screen.findByText('Docs on compliance')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Close' }))

    expect(window.location.search).toBe('?buildingId=3')
  })

  it('closing a panel opened from the page steps back over its history entry', async () => {
    const back = vi.spyOn(window.history, 'back').mockImplementation(() => {})
    window.history.replaceState(null, '', '/dashboard')
    openPanel('docs')
    render(<SidePanels />)

    await userEvent.click(screen.getByRole('button', { name: 'Close' }))

    expect(back).toHaveBeenCalledTimes(1)
    back.mockRestore()
  })

  it('keeps the current query for modifier clicks', () => {
    window.history.replaceState(null, '', '/dashboard?keep=1')
    render(<PanelLink panel="data">Datasets</PanelLink>)

    const link = screen.getByRole('link', { name: 'Datasets' })
    expect(link).toHaveAttribute('href', '/dashboard?keep=1&panel=data')
    expect(fireEvent.click(link, { metaKey: true })).toBe(true)
    expect(window.location.search).toBe('?keep=1')
  })
})
