import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { DocumentPage } from '@/components/docs/document-page'

describe('DocumentPage', () => {
  it('jumps back to the Guidance tab when a contents link is used from another tab', () => {
    render(<DocumentPage />)

    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Examples' }))
    fireEvent.click(screen.getByRole('tab', { name: 'Examples' }))
    expect(screen.queryByRole('heading', { name: 'Enforcement rules' })).not.toBeInTheDocument()

    const link = screen.getByRole('link', { name: /enforcement rules/i })
    fireEvent.click(link)

    expect(screen.getByRole('tab', { name: 'Guidance' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { name: 'Enforcement rules' })).toBeInTheDocument()
    expect(link).toHaveAttribute('aria-current', 'location')
    expect(HTMLElement.prototype.scrollIntoView).toHaveBeenCalled()
  })

  it('opens the Compliance tab from the rail and filters requirements down to a resettable empty state', () => {
    render(<DocumentPage />)

    const link = screen.getByRole('link', { name: /article requirements/i })
    fireEvent.click(link)
    expect(screen.getByRole('tab', { name: 'Compliance' })).toHaveAttribute('aria-selected', 'true')
    expect(link).toHaveAttribute('aria-current', 'location')
    expect(screen.getByRole('cell', { name: 'Human Oversight' })).toBeInTheDocument()

    fireEvent.change(screen.getByRole('searchbox', { name: /search requirements/i }), {
      target: { value: 'article 72' },
    })
    expect(screen.getByText('No matching requirements')).toBeInTheDocument()
    expect(screen.queryByRole('cell', { name: 'Human Oversight' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }))
    expect(screen.getByRole('cell', { name: 'Human Oversight' })).toBeInTheDocument()
  })
})
