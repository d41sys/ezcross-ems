import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { EditorDock } from '@/components/energy-system/editor-dock'

function dock(props: { components?: boolean; installed?: React.ReactNode; closeSignal?: number }) {
  return (
    <EditorDock
      lecs={[]}
      activeLecId={null}
      hoveredLecId={null}
      onHoverLec={vi.fn()}
      onSelectLec={vi.fn()}
      templates={[]}
      onApplyTemplate={vi.fn()}
      onDeleteTemplate={vi.fn()}
      selectedCount={0}
      onSaveTemplate={vi.fn()}
      {...props}
    />
  )
}

const tools = () =>
  within(screen.getByRole('toolbar', { name: 'Editor tools' }))
    .getAllByRole('button')
    .map((button) => button.getAttribute('aria-label'))

describe('EditorDock', () => {
  it('offers the components only where they can be dropped, and keeps the AI agent button last', () => {
    const { rerender } = render(dock({ components: true }))
    expect(tools()).toEqual(['Components', 'Communities', 'Templates', 'Open AI agent'])

    rerender(dock({}))
    expect(tools()).toEqual(['Communities', 'Templates', 'Open AI agent'])
  })

  it('closes the components panel when the view stops taking drops, and asks for the AI agent pane', async () => {
    const { rerender } = render(dock({ components: true }))
    await userEvent.click(screen.getByRole('button', { name: 'Components' }))
    expect(screen.getByTitle('Drag to add Building')).toBeInTheDocument()

    rerender(dock({}))
    expect(screen.queryByTitle('Drag to add Building')).not.toBeInTheDocument()

    const toggled = vi.fn()
    window.addEventListener('agent:toggle', toggled)
    await userEvent.click(screen.getByRole('button', { name: 'Open AI agent' }))
    window.removeEventListener('agent:toggle', toggled)
    expect(toggled).toHaveBeenCalledTimes(1)
  })

  it('keeps the Installed panel open on a canvas click, which closes the other panels', async () => {
    const { rerender } = render(dock({ installed: 'Solar 200 kW', closeSignal: 0 }))
    expect(tools()[0]).toBe('Installed')

    await userEvent.click(screen.getByRole('button', { name: 'Installed' }))
    rerender(dock({ installed: 'Solar 200 kW', closeSignal: 1 }))
    expect(screen.getByText('Solar 200 kW')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Communities' }))
    expect(screen.queryByText('Solar 200 kW')).not.toBeInTheDocument()
    rerender(dock({ installed: 'Solar 200 kW', closeSignal: 2 }))
    expect(screen.getByRole('button', { name: 'Communities' })).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(screen.getByRole('button', { name: 'Installed' }))
    await userEvent.click(screen.getByRole('button', { name: 'Installed' }))
    expect(screen.queryByText('Solar 200 kW')).not.toBeInTheDocument()
  })
})
