import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { WorkspaceSwitcher } from '@/components/workspace/workspace-switcher'

const setActiveWorkspace = vi.fn()

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => ({
    activeWorkspaceId: 1,
    setActiveWorkspace,
    workspaces: [
      {
        id: 1,
        name: 'DigiRES Demo',
        slug: 'digires-demo',
        description: null,
        owner_id: 1,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
        member_count: 1,
      },
    ],
  }),
}))

describe('WorkspaceSwitcher', () => {
  it('uses the workspace brand logo instead of a generated letter avatar', () => {
    render(<WorkspaceSwitcher />)

    const logo = screen.getByLabelText('DigiRES Demo workspace logo')

    // jsdom 31 resolves url() to an absolute address in computed style, so check the inline style.
    expect(logo.style.backgroundImage).toContain('/brand/digires.svg')
    expect(logo).toHaveClass('h-5', 'w-5', 'bg-contain')
    expect(logo).not.toHaveClass('border', 'bg-surface-0', 'rounded-[6px]')
    expect(logo).not.toHaveTextContent('D')
  })

  it('links workspace creation and management to first-class workspace routes', () => {
    render(<WorkspaceSwitcher />)
    fireEvent.pointerDown(screen.getByRole('button', { name: /switch workspace/i }))

    expect(screen.getByRole('menuitem', { name: /new workspace/i })).toHaveAttribute(
      'href',
      '/workspaces?create=1',
    )
    expect(screen.getByRole('menuitem', { name: /manage workspace/i })).toHaveAttribute(
      'href',
      '/workspaces',
    )
  })
})
