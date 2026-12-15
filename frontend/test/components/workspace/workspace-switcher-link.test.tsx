import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { WorkspaceSwitcher } from '@/components/workspace/workspace-switcher'
import { WorkspacesClient } from '@/components/workspace/workspaces-client'

const mockGetWorkspaces = vi.fn()
const mockGetWorkspaceMembers = vi.fn()
const mockGetWorkspaceInvites = vi.fn()

vi.mock('@/lib/api/workspaces', () => ({
  getWorkspaces: (...args: unknown[]) => mockGetWorkspaces(...args),
  getWorkspaceMembers: (...args: unknown[]) => mockGetWorkspaceMembers(...args),
  getWorkspaceInvites: (...args: unknown[]) => mockGetWorkspaceInvites(...args),
  createWorkspace: vi.fn(),
  createWorkspaceInvite: vi.fn(),
  removeWorkspaceMember: vi.fn(),
  revokeWorkspaceInvite: vi.fn(),
  updateWorkspace: vi.fn(),
  updateWorkspaceMember: vi.fn(),
}))

const mockStore = {
  activeWorkspaceId: 1,
  setActiveWorkspace: vi.fn(),
  setWorkspaces: vi.fn(),
  workspaces: [
    {
      id: 1,
      name: 'TU/e Research Lab',
      slug: 'tue-research-lab',
      description: null,
      owner_id: 1,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      member_count: 1,
    },
  ],
}

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: Object.assign(() => mockStore, {
    getState: () => mockStore,
  }),
}))

describe('Workspace switcher link & mounted ?create=1 sync', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGetWorkspaces.mockResolvedValue(mockStore.workspaces)
    mockGetWorkspaceMembers.mockResolvedValue([])
    mockGetWorkspaceInvites.mockResolvedValue([])
  })

  it('points "New workspace" to /workspaces?create=1 and never the 404 /workspaces/new path', () => {
    render(<WorkspaceSwitcher />)
    fireEvent.pointerDown(screen.getByRole('button', { name: /switch workspace/i }))

    const newWorkspaceLink = screen.getByRole('menuitem', { name: /new workspace/i })
    expect(newWorkspaceLink).toHaveAttribute('href', '/workspaces?create=1')
    expect(newWorkspaceLink.getAttribute('href')).not.toContain('/workspaces/new')
  })

  it('opens the Create workspace dialog when openCreate flips from false to true while mounted', async () => {
    const { rerender } = render(<WorkspacesClient token="token" openCreate={false} />)

    await waitFor(() => expect(mockGetWorkspaces).toHaveBeenCalledWith('token'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    rerender(<WorkspacesClient token="token" openCreate={true} />)
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })
})
