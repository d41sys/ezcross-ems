import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

describe('Dialog primitives', () => {
  it('applies unified 16px dialog shell and 3-band chrome by default', () => {
    render(
      <Dialog open onOpenChange={() => {}}>
        <DialogContent size="md">
          <DialogHeader
            icon={<svg data-testid="header-icon" />}
            below={<div data-testid="header-strip">Live summary</div>}
          >
            <DialogTitle>Unified modal</DialogTitle>
            <DialogDescription>Shared chrome across all dialogs.</DialogDescription>
          </DialogHeader>
          <DialogBody>
            <p>Scrollable content</p>
          </DialogBody>
          <DialogFooter>
            <span>Footer actions</span>
          </DialogFooter>
        </DialogContent>
      </Dialog>,
    )

    const dialog = screen.getByRole('dialog')
    expect(dialog.className).toContain('rounded-2xl')
    expect(dialog.className).toContain('overflow-hidden')
    expect(dialog.className).toContain('p-0')
    expect(dialog.className).toContain('shadow-none')

    expect(screen.getByTestId('header-icon')).toBeInTheDocument()
    expect(screen.getByTestId('header-strip')).toHaveTextContent('Live summary')
    expect(screen.getByRole('heading', { name: 'Unified modal' })).toBeInTheDocument()
    expect(screen.getByText('Shared chrome across all dialogs.')).toBeInTheDocument()
    expect(screen.getByText('Scrollable content')).toBeInTheDocument()
    expect(screen.getByText('Footer actions')).toBeInTheDocument()
  })

  it('supports danger icon tone on DialogHeader', () => {
    render(
      <Dialog open onOpenChange={() => {}}>
        <DialogContent>
          <DialogHeader icon={<svg data-testid="danger-icon" />} iconTone="danger">
            <DialogTitle>Danger modal</DialogTitle>
          </DialogHeader>
        </DialogContent>
      </Dialog>,
    )

    const badge = screen.getByTestId('danger-icon').parentElement
    expect(badge?.className).toContain('bg-(--danger-surface)')
    expect(badge?.className).toContain('text-(--danger-foreground)')
  })
})
