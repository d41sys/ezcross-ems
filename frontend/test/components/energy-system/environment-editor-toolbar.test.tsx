import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { EnvironmentEditorToolbar } from '@/components/energy-system/environment-editor-toolbar'

function renderToolbar(overrides: Partial<Parameters<typeof EnvironmentEditorToolbar>[0]> = {}) {
  const handlers = {
    onEnvironmentSelect: vi.fn(),
    onSearchOpen: vi.fn(),
    onRunPanelToggle: vi.fn(),
    onStatusToggle: vi.fn(),
    onRename: vi.fn(),
  }
  render(
    <EnvironmentEditorToolbar
      title="New agent"
      status="DRAFT"
      tabs={null}
      environments={[
        { id: 1, name: 'New agent' },
        { id: 2, name: 'Other site' },
      ]}
      currentId={1}
      runPanelOpen={false}
      updatingStatus={false}
      onVisualizationOpen={vi.fn()}
      onCompareRunsOpen={vi.fn()}
      onImportMetadata={vi.fn()}
      onExportMetadata={vi.fn()}
      onDelete={vi.fn()}
      {...handlers}
      {...overrides}
    />,
  )
  return handlers
}

describe('EnvironmentEditorToolbar', () => {
  it('names the environment as the page heading with its status', () => {
    renderToolbar()

    expect(screen.getByRole('heading', { level: 1, name: 'New agent' })).toBeInTheDocument()
    expect(screen.getByText('Draft')).toBeInTheDocument()
  })

  it('opens search, toggles the run panel and publishes', () => {
    const handlers = renderToolbar()

    fireEvent.click(screen.getByRole('button', { name: /search routes and actions/i }))
    expect(handlers.onSearchOpen).toHaveBeenCalledTimes(1)

    const run = screen.getByRole('button', { name: /new run/i })
    expect(run).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(run)
    expect(handlers.onRunPanelToggle).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(handlers.onStatusToggle).toHaveBeenCalledTimes(1)
    expect(handlers.onRename).not.toHaveBeenCalled()
  })

  it('offers to move a published environment back to draft', () => {
    renderToolbar({ status: 'PUBLISHED' })

    expect(screen.getByRole('button', { name: 'Move to draft' })).toBeInTheDocument()
  })
})
