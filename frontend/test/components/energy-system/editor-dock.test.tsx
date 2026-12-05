import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { EditorDock } from '@/components/energy-system/editor-dock'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

function dock(props: { components?: boolean; installed?: React.ReactNode; closeSignal?: number; searchOpen?: boolean; onSearch?: () => void }) {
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
    await waitFor(() => expect(screen.queryByTitle('Drag to add Building')).not.toBeInTheDocument())

    const toggled = vi.fn()
    window.addEventListener('agent:toggle', toggled)
    await userEvent.click(screen.getByRole('button', { name: 'Open AI agent' }))
    window.removeEventListener('agent:toggle', toggled)
    expect(toggled).toHaveBeenCalledTimes(1)
  })

  it('opens tools without blocking the canvas and returns focus on Escape', async () => {
    render(dock({ installed: 'Solar 200 kW' }))

    await userEvent.click(screen.getByRole('button', { name: 'Installed' }))
    expect(screen.getByRole('region', { name: 'Installed' })).toHaveTextContent('Solar 200 kW')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    const installed = screen.getByRole('button', { name: 'Installed' })
    expect(installed).toHaveAttribute('aria-pressed', 'true')

    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Installed' })).not.toBeInTheDocument())
    expect(installed).toHaveFocus()

    await userEvent.click(screen.getByRole('button', { name: 'Templates' }))
    expect(screen.getByRole('region', { name: 'Templates' })).toHaveTextContent('No templates yet')
  })

  it('applies a community from the tool panel, closes it, and clears the map highlight', async () => {
    const onSelectLec = vi.fn()
    const onHoverLec = vi.fn()
    render(
      <EditorDock
        lecs={[{ id: 7, name: 'North', color: '#0b6e3b', building_ids: [1, 2], transformer_capacity_kw: 400 }]}
        activeLecId={null}
        hoveredLecId={null}
        onHoverLec={onHoverLec}
        onSelectLec={onSelectLec}
        templates={[]}
        onApplyTemplate={vi.fn()}
        onDeleteTemplate={vi.fn()}
        selectedCount={0}
        onSaveTemplate={vi.fn()}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Communities' }))
    await userEvent.click(within(screen.getByRole('region', { name: 'Communities' })).getByRole('button', { name: /North/ }))

    expect(onSelectLec).toHaveBeenCalledWith(7)
    expect(onHoverLec).toHaveBeenLastCalledWith(null)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Communities' })).not.toBeInTheDocument())
  })

  it('closes the components palette on a canvas click', async () => {
    const { rerender } = render(dock({ components: true, closeSignal: 0 }))
    await userEvent.click(screen.getByRole('button', { name: 'Components' }))
    expect(screen.getByTitle('Drag to add Building')).toBeInTheDocument()

    rerender(dock({ components: true, closeSignal: 1 }))
    await waitFor(() => expect(screen.queryByTitle('Drag to add Building')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'Components' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('starts with every tool closed at any width, and opens Installed on request', async () => {
    vi.mocked(window.matchMedia).mockImplementation((query) => ({ matches: true, media: query }) as MediaQueryList)
    render(dock({ installed: 'Solar 200 kW' }))
    expect(screen.queryByText('Solar 200 kW')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Installed' })).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(screen.getByRole('button', { name: 'Installed' }))
    expect(screen.getByText('Solar 200 kW')).toBeInTheDocument()
  })

  it('marks the AI agent button selected the way it marks any other open tool', async () => {
    render(dock({ components: true }))
    await userEvent.click(screen.getByRole('button', { name: 'Components' }))
    const components = screen.getByRole('button', { name: 'Components' })
    const agent = screen.getByRole('button', { name: 'Open AI agent' })
    expect(agent.className).not.toBe(components.className)

    act(() => useEnvironmentTabsStore.setState({ agentOpen: true }))
    expect(agent).toHaveAttribute('aria-pressed', 'true')
    expect(agent.className).toBe(components.className)
    act(() => useEnvironmentTabsStore.setState({ agentOpen: false }))
  })

  it('offers map search in the existing toolbar without opening a tool dialog', async () => {
    const onSearch = vi.fn()
    render(dock({ onSearch, searchOpen: true }))
    const search = within(screen.getByRole('toolbar', { name: 'Editor tools' })).getByRole('button', { name: 'Search map' })
    expect(search).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(search)
    expect(onSearch).toHaveBeenCalledOnce()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
