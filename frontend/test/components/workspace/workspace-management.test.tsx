import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { WorkspaceManagementPanel } from '@/components/workspace/workspace-management-panel'
import { WorkspacesClient } from '@/components/workspace/workspaces-client'
import { createWorkspace, getWorkspaces } from '@/lib/api/workspaces'
import type { Workspace, WorkspaceInvite, WorkspaceMember } from '@/types/workspace'

vi.mock('@/lib/api/workspaces', () => ({
  getWorkspaces: vi.fn(),
  getWorkspaceMembers: vi.fn(async () => []),
  getWorkspaceInvites: vi.fn(async () => []),
  createWorkspace: vi.fn(),
  createWorkspaceInvite: vi.fn(),
  removeWorkspaceMember: vi.fn(),
  revokeWorkspaceInvite: vi.fn(),
  updateWorkspace: vi.fn(),
  updateWorkspaceMember: vi.fn(),
}))

// Same store shape without `persist`: the unit environment has no usable localStorage.
vi.mock('@/stores/workspace-store', async () => {
  // vi.mock factories are hoisted above static imports, so zustand is loaded here.
  const { create } = await import('zustand')
  type State = {
    activeWorkspaceId: number | null
    workspaces: Workspace[]
    setActiveWorkspace: (id: number) => void
    setWorkspaces: (workspaces: Workspace[]) => void
  }
  return {
    useWorkspaceStore: create<State>()((set) => ({
      activeWorkspaceId: null,
      workspaces: [],
      setActiveWorkspace: (id) => set({ activeWorkspaceId: id }),
      setWorkspaces: (workspaces) => set({ workspaces }),
    })),
  }
})

const workspace: Workspace = {
  id: 7,
  name: 'District Lab',
  slug: 'district-lab',
  description: 'Planning workspace',
  owner_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
  member_count: 2,
}

const members: WorkspaceMember[] = [
  {
    id: 1,
    workspace_id: 7,
    user_id: 1,
    role: 'OWNER',
    joined_at: '2026-01-01T00:00:00Z',
    user_email: 'owner@digires.eu',
    user_name: 'Owner User',
  },
  {
    id: 2,
    workspace_id: 7,
    user_id: 2,
    role: 'MEMBER',
    joined_at: '2026-01-02T00:00:00Z',
    user_email: 'member@digires.eu',
    user_name: 'Member User',
  },
]

const invites: WorkspaceInvite[] = [
  {
    id: 3,
    workspace_id: 7,
    email: 'invitee@digires.eu',
    role: 'VIEWER',
    status: 'PENDING',
    expires_at: '2026-01-09T00:00:00Z',
    created_at: '2026-01-02T00:00:00Z',
  },
]

function renderPanel(overrides: Partial<Parameters<typeof WorkspaceManagementPanel>[0]> = {}) {
  const props = {
    workspace,
    members,
    invites,
    onUpdateWorkspace: vi.fn(),
    onInviteMember: vi.fn(),
    onChangeMemberRole: vi.fn(),
    onRemoveMember: vi.fn(),
    onRevokeInvite: vi.fn(),
    ...overrides,
  }
  render(<WorkspaceManagementPanel {...props} />)
  return props
}

describe('WorkspaceManagementPanel', () => {
  it('shows the workspace summary with members first and invites on their own tab', () => {
    renderPanel()

    expect(screen.getByText('district-lab')).toBeInTheDocument()
    expect(screen.getByText('owner@digires.eu')).toBeInTheDocument()

    fireEvent.mouseDown(screen.getByRole('tab', { name: /invites/i }))
    expect(screen.getByText('invitee@digires.eu')).toBeInTheDocument()
  })

  it('saves only changed settings and sends invites through explicit handlers', async () => {
    const { onUpdateWorkspace, onInviteMember } = renderPanel({ invites: [] })

    fireEvent.mouseDown(screen.getByRole('tab', { name: /settings/i }))
    const save = screen.getByRole('button', { name: /save changes/i })
    expect(save).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Workspace name'), {
      target: { value: 'District Operations Lab' },
    })
    fireEvent.click(save)

    await waitFor(() => {
      expect(onUpdateWorkspace).toHaveBeenCalledWith(7, {
        name: 'District Operations Lab',
        description: 'Planning workspace',
      })
    })

    fireEvent.mouseDown(screen.getByRole('tab', { name: /invites/i }))
    fireEvent.change(screen.getByLabelText('Invite email'), {
      target: { value: 'new-user@digires.eu' },
    })
    fireEvent.click(screen.getByRole('button', { name: /send invite/i }))

    await waitFor(() => {
      expect(onInviteMember).toHaveBeenCalledWith(7, {
        email: 'new-user@digires.eu',
        role: 'MEMBER',
      })
    })
  })
})

describe('WorkspacesClient', () => {
  it('creates a workspace from the page header and makes it active', async () => {
    const created: Workspace = { ...workspace, id: 8, name: 'Antwerpen Nieuw Zuid', slug: 'antwerpen' }
    vi.mocked(getWorkspaces).mockResolvedValue([workspace])
    vi.mocked(createWorkspace).mockResolvedValue(created)

    render(<WorkspacesClient token="t" />)

    expect(await screen.findByRole('radio', { name: 'District Lab' })).toHaveAttribute(
      'aria-checked',
      'true',
    )

    fireEvent.click(screen.getByRole('button', { name: /new workspace/i }))
    fireEvent.change(await screen.findByLabelText('New workspace name'), {
      target: { value: 'Antwerpen Nieuw Zuid' },
    })
    fireEvent.click(screen.getByRole('button', { name: /create workspace/i }))

    await waitFor(() => {
      expect(screen.getByRole('radio', { name: 'Antwerpen Nieuw Zuid' })).toHaveAttribute(
        'aria-checked',
        'true',
      )
    })
    expect(createWorkspace).toHaveBeenCalledWith('t', {
      name: 'Antwerpen Nieuw Zuid',
      description: '',
    })
  })
})
