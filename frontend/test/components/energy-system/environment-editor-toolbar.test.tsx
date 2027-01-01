import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { EnvironmentEditorToolbar } from '@/components/energy-system/environment-editor-toolbar'

function renderToolbar(overrides: Partial<Parameters<typeof EnvironmentEditorToolbar>[0]> = {}) {
  const handlers = {
    onRunPanelToggle: vi.fn(),
    onCreateTemplate: vi.fn(),
    onStatusToggle: vi.fn(),
    onRename: vi.fn(),
    onCopy: vi.fn(),
  }
  render(
    <EnvironmentEditorToolbar
      title="New agent"
      status="DRAFT"
      runPanelOpen={false}
      updatingStatus={false}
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

  it('toggles the run panel and publishes', () => {
    const handlers = renderToolbar()

    const run = screen.getByRole('button', { name: /new experiment/i })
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

  it('links back only to a path on this site', () => {
    renderToolbar({ returnTo: '/experiments?wizard=reopen' })
    expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute('href', '/experiments?wizard=reopen')

    for (const returnTo of ['//evil.example/x', 'https://evil.example', 'javascript:alert(1)']) {
      cleanup()
      renderToolbar({ returnTo })
      expect(screen.queryByRole('link', { name: 'Back' })).not.toBeInTheDocument()
    }
  })
})
