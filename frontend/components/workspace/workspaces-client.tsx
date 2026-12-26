'use client'

import {
  startTransition,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { Building2, Plus } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Card,
  EmptyState,
  PageHeader,
  Skeleton,
  Text,
  ToolbarSearch,
} from '@/components/ui'
import { WorkspaceAvatar } from './workspace-avatar'
import { WorkspaceCreateDialog } from './workspace-create-dialog'
import { WorkspaceManagementPanel } from './workspace-management-panel'
import {
  createWorkspace,
  createWorkspaceInvite,
  getWorkspaceInvites,
  getWorkspaceMembers,
  getWorkspaces,
  removeWorkspaceMember,
  revokeWorkspaceInvite,
  updateWorkspace,
  updateWorkspaceMember,
} from '@/lib/api/workspaces'
import { useWorkspaceStore } from '@/stores/workspace-store'
import type {
  Workspace,
  WorkspaceInvite,
  WorkspaceMember,
  WorkspaceRole,
} from '@/types/workspace'

interface WorkspacesClientProps {
  token: string
  /** Open the create dialog when navigated to with `?create=1`. */
  openCreate?: boolean
}

export function WorkspacesClient({ token, openCreate = false }: WorkspacesClientProps) {
  const {
    activeWorkspaceId,
    setActiveWorkspace,
    setWorkspaces: setStoredWorkspaces,
  } = useWorkspaceStore()
  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [members, setMembers] = useState<WorkspaceMember[]>([])
  const [invites, setInvites] = useState<WorkspaceInvite[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [createOpen, setCreateOpen] = useState(openCreate)

  useEffect(() => {
    if (openCreate) setCreateOpen(true)
  }, [openCreate])

  const selectedWorkspace =
    workspaces.find((ws) => ws.id === activeWorkspaceId) ?? workspaces[0] ?? null
  const selectedWorkspaceId = selectedWorkspace?.id ?? null

  const loadWorkspaces = useCallback(async () => {
    try {
      const data = await getWorkspaces(token)
      startTransition(() => {
        setWorkspaces(data)
        setStoredWorkspaces(data)
        if (data.length > 0) {
          // Read the store at resolve time: depending on `activeWorkspaceId` would
          // refetch the list on every switch and undo a just-created selection.
          const currentId = useWorkspaceStore.getState().activeWorkspaceId
          if (!data.some((ws) => ws.id === currentId)) {
            setActiveWorkspace(data[0].id)
          }
        }
      })
    } catch (err) {
      startTransition(() => {
        setError(err instanceof Error ? err.message : 'Failed to load workspaces')
      })
    } finally {
      startTransition(() => {
        setLoading(false)
      })
    }
  }, [setActiveWorkspace, setStoredWorkspaces, token])

  /** `isCurrent` drops a response that arrives after the user switched to another workspace. */
  const loadWorkspaceAccess = useCallback(async (isCurrent: () => boolean) => {
    if (!selectedWorkspaceId) {
      setMembers([])
      setInvites([])
      return
    }

    try {
      const [membersData, invitesData] = await Promise.all([
        getWorkspaceMembers(token, selectedWorkspaceId),
        getWorkspaceInvites(token, selectedWorkspaceId),
      ])
      if (!isCurrent()) return
      startTransition(() => {
        setMembers(membersData)
        setInvites(invitesData)
      })
    } catch (err) {
      if (!isCurrent()) return
      startTransition(() => {
        setError(err instanceof Error ? err.message : 'Failed to load workspace access')
      })
    }
  }, [selectedWorkspaceId, token])

  useEffect(() => {
    void loadWorkspaces()
  }, [loadWorkspaces])

  useEffect(() => {
    let current = true
    void loadWorkspaceAccess(() => current)
    return () => {
      current = false
    }
  }, [loadWorkspaceAccess])

  /** Rejects on failure so the create dialog stays open with the error and the draft. */
  async function handleCreateWorkspace(data: { name: string; description: string }) {
    setSaving(true)
    setError(null)
    try {
      const created = await createWorkspace(token, data)
      startTransition(() => {
        setWorkspaces((prev) => [created, ...prev])
        setStoredWorkspaces([created, ...workspaces])
        setActiveWorkspace(created.id)
      })
    } finally {
      setSaving(false)
    }
  }

  async function handleUpdateWorkspace(
    workspaceId: number,
    data: { name: string; description: string },
  ) {
    setSaving(true)
    setError(null)
    try {
      const updated = await updateWorkspace(token, workspaceId, data)
      startTransition(() => {
        setWorkspaces((prev) => prev.map((ws) => (ws.id === workspaceId ? updated : ws)))
        setStoredWorkspaces(workspaces.map((ws) => (ws.id === workspaceId ? updated : ws)))
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update workspace')
    } finally {
      setSaving(false)
    }
  }

  /** Shows the error and rejects, so the invite form keeps the typed email. */
  async function handleInviteMember(
    workspaceId: number,
    data: { email: string; role: WorkspaceRole },
  ) {
    setError(null)
    try {
      const invite = await createWorkspaceInvite(token, workspaceId, data)
      startTransition(() => {
        setInvites((prev) => [invite, ...prev])
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to invite member')
      throw err
    }
  }

  async function handleChangeMemberRole(
    workspaceId: number,
    userId: number,
    role: WorkspaceRole,
  ) {
    setError(null)
    try {
      const updated = await updateWorkspaceMember(token, workspaceId, userId, role)
      startTransition(() => {
        setMembers((prev) => prev.map((m) => (m.user_id === userId ? updated : m)))
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update member role')
    }
  }

  async function handleRemoveMember(workspaceId: number, userId: number) {
    setError(null)
    try {
      await removeWorkspaceMember(token, workspaceId, userId)
      startTransition(() => {
        setMembers((prev) => prev.filter((m) => m.user_id !== userId))
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove member')
    }
  }

  async function handleRevokeInvite(workspaceId: number, inviteId: number) {
    setError(null)
    try {
      await revokeWorkspaceInvite(token, workspaceId, inviteId)
      startTransition(() => {
        setInvites((prev) => prev.filter((i) => i.id !== inviteId))
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to revoke invite')
    }
  }

  const filteredWorkspaces = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return workspaces
    return workspaces.filter(
      (ws) =>
        ws.name.toLowerCase().includes(q) ||
        ws.slug.toLowerCase().includes(q) ||
        (ws.description && ws.description.toLowerCase().includes(q)),
    )
  }, [searchQuery, workspaces])

  const header = (
    <PageHeader
      title="Workspaces"
      description="Planning contexts with their own environments, simulations and team access."
      actions={
        <Button type="button" size="sm" onClick={() => setCreateOpen(true)}>
          <Plus aria-hidden="true" />
          New workspace
        </Button>
      }
    />
  )

  let content: ReactNode
  if (loading) {
    content = <WorkspacesSkeleton />
  } else if (workspaces.length === 0) {
    // Nothing loaded is not the same as nothing there.
    content = error ? null : (
      <EmptyState
        variant="dashed"
        icon={<Building2 />}
        title="No workspaces yet"
        description="Create a workspace to organise environments and invite your team."
        action={
          <Button type="button" onClick={() => setCreateOpen(true)}>
            <Plus aria-hidden="true" />
            Create workspace
          </Button>
        }
      />
    )
  } else {
    content = (
      <div className="grid items-start gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <nav aria-label="Your workspaces" className="flex flex-col gap-3">
          <div className="flex items-center justify-between gap-2">
            <Text variant="eyebrow">Your workspaces</Text>
            <Text as="span" mono size="xs" tone="muted">
              {filteredWorkspaces.length === workspaces.length
                ? workspaces.length
                : `${filteredWorkspaces.length}/${workspaces.length}`}
            </Text>
          </div>
          {workspaces.length > 4 && (
            <ToolbarSearch
              value={searchQuery}
              onValueChange={setSearchQuery}
              placeholder="Filter workspaces…"
              aria-label="Filter workspaces"
              className="sm:max-w-none"
            />
          )}
          {filteredWorkspaces.length === 0 ? (
            <EmptyState
              size="compact"
              icon={<Building2 />}
              title="No match"
              description={`No workspace matches "${searchQuery}".`}
              onReset={() => setSearchQuery('')}
              resetLabel="Clear filter"
            />
          ) : (
            <div role="radiogroup" aria-label="Active workspace" className="flex flex-col gap-2">
              {filteredWorkspaces.map((ws) => (
                <Card
                  key={ws.id}
                  selectable
                  selectionMode="single"
                  selected={ws.id === selectedWorkspaceId}
                  aria-label={ws.name}
                  onClick={() => setActiveWorkspace(ws.id)}
                  className="flex items-center gap-3 p-3 pr-10"
                >
                  <WorkspaceAvatar name={ws.name} size="md" />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <Text size="sm" weight="medium" leading="snug" truncate>
                      {ws.name}
                    </Text>
                    <Text size="xs" tone="muted" truncate>
                      <Text as="span" mono>
                        {ws.member_count ?? 1}
                      </Text>{' '}
                      member{(ws.member_count ?? 1) === 1 ? '' : 's'}
                    </Text>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </nav>

        {selectedWorkspace && (
          <WorkspaceManagementPanel
            key={selectedWorkspace.id}
            workspace={selectedWorkspace}
            members={members}
            invites={invites}
            saving={saving}
            onUpdateWorkspace={handleUpdateWorkspace}
            onInviteMember={handleInviteMember}
            onChangeMemberRole={handleChangeMemberRole}
            onRemoveMember={handleRemoveMember}
            onRevokeInvite={handleRevokeInvite}
          />
        )}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-6">
      {header}
      {error && <Alert variant="danger" description={error} />}
      {content}
      <WorkspaceCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreateWorkspace={handleCreateWorkspace}
      />
    </div>
  )
}

/** Layout-matched placeholder: workspace list on the left, detail panel on the right. */
export function WorkspacesSkeleton() {
  return (
    <div
      aria-busy="true"
      aria-label="Loading workspaces"
      className="grid items-start gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]"
    >
      <div className="flex flex-col gap-3">
        <Skeleton className="h-3 w-28 rounded" />
        {[0, 1, 2].map((row) => (
          <Card
            key={row}
            className="flex items-center gap-3 p-3"
          >
            <Skeleton className="size-6 rounded-md" />
            <div className="flex flex-1 flex-col gap-1.5">
              <Skeleton className="h-3.5 w-3/4 rounded" />
              <Skeleton className="h-3 w-16 rounded" />
            </div>
          </Card>
        ))}
      </div>
      <div className="flex flex-col gap-4">
        <Card className="flex items-start gap-4 p-5">
          <Skeleton className="size-10 rounded-md" />
          <div className="flex flex-1 flex-col gap-2">
            <Skeleton className="h-5 w-56 rounded" />
            <Skeleton className="h-3 w-32 rounded" />
            <Skeleton className="h-3 w-full max-w-md rounded" />
          </div>
        </Card>
        <Skeleton className="h-9 w-72 rounded-md" />
        <Card className="flex flex-col gap-3 p-5">
          <Skeleton className="h-4 w-40 rounded" />
          <Skeleton className="h-3 w-64 rounded" />
          {[0, 1, 2].map((row) => (
            <Skeleton key={row} className="h-10 w-full rounded-md" />
          ))}
        </Card>
      </div>
    </div>
  )
}
