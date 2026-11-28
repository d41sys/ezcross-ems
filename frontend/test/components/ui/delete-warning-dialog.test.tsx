import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ConfirmDialog } from '@/components/ui/dialog'

describe('ConfirmDialog', () => {
  it('renders a clear permanent delete warning and confirms the action', () => {
    const onConfirm = vi.fn()
    const onOpenChange = vi.fn()

    render(
      <ConfirmDialog
        open={true}
        onOpenChange={onOpenChange}
        title="Delete dataset"
        itemKind="Dataset"
        itemName="load-profile.csv"
        consequence="Any experiments using this file will keep their saved results, but this source file will no longer be available."
        onConfirm={onConfirm}
      />,
    )

    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Delete dataset' })).toBeInTheDocument()
    expect(screen.getByText('Dataset')).toBeInTheDocument()
    expect(screen.getByText('load-profile.csv')).toBeInTheDocument()
    expect(screen.getByText(/cannot be undone/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('keeps the confirm button disabled while loading', () => {
    render(
      <ConfirmDialog
        open={true}
        onOpenChange={() => {}}
        title="Delete experiment"
        itemKind="Experiment"
        itemName="Forecast run"
        confirmLoading={true}
        onConfirm={() => {}}
      />,
    )

    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
  })

  it('supports typing-to-confirm when confirmWord is provided', () => {
    const onConfirm = vi.fn()
    render(
      <ConfirmDialog
        open={true}
        onOpenChange={() => {}}
        title="Delete project"
        itemName="North Sea Flex Lab"
        confirmWord="North Sea Flex Lab"
        onConfirm={onConfirm}
      />,
    )

    const confirmBtn = screen.getByRole('button', { name: 'Delete' })
    expect(confirmBtn).toBeDisabled()

    const input = screen.getByPlaceholderText('North Sea Flex Lab')
    fireEvent.change(input, { target: { value: 'Wrong word' } })
    expect(confirmBtn).toBeDisabled()

    fireEvent.change(input, { target: { value: 'North Sea Flex Lab' } })
    expect(confirmBtn).not.toBeDisabled()
    fireEvent.click(confirmBtn)
    expect(onConfirm).toHaveBeenCalledOnce()
  })
})
