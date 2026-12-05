'use client'

import { useState, type ChangeEvent, type FormEvent } from 'react'
import { UserPlus } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
  Input,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  Textarea,
} from '@/components/ui'
import { formatDate } from '@/lib/formatters'
import type {
  Workspace,
  WorkspaceInvite,
  WorkspaceMember,
  WorkspaceRole,
} from '@/types/workspace'
import { WorkspaceAvatar } from './workspace-avatar'
import { WorkspaceMembersTable } from './workspace-members-table'
import { WorkspaceInvitesCard } from './workspace-invites-card'

export type WorkspaceDraft = {
  name: string
  description: string
}

export interface WorkspaceManagementPanelProps {
  /** The active workspace being managed. */
  workspace: Workspace
  members: WorkspaceMember[]
  invites: WorkspaceInvite[]
  saving?: boolean
  onUpdateWorkspace: (workspaceId: number, data: WorkspaceDraft) => void | Promise<void>
  onInviteMember: (
    workspaceId: number,
    data: { email: string; role: WorkspaceRole },
  ) => void | Promise<void>
  onChangeMemberRole: (
    workspaceId: number,
    userId: number,
    role: WorkspaceRole,
  ) => void | Promise<void>
  onRemoveMember: (workspaceId: number, userId: number) => void | Promise<void>
  onRevokeInvite: (workspaceId: number, inviteId: number) => void | Promise<void>
}

type PanelTab = 'members' | 'invites' | 'settings'

/**
 * Detail view of the active workspace: identity summary, then Members, Invites
 * and Settings as page sections.
 */
export function WorkspaceManagementPanel({
  workspace,
  members,
  invites,
  saving = false,
  onUpdateWorkspace,
  onInviteMember,
  onChangeMemberRole,
  onRemoveMember,
  onRevokeInvite,
}: WorkspaceManagementPanelProps) {
  const [tab, setTab] = useState<PanelTab>('members')
  const [draftById, setDraftById] = useState<Record<number, WorkspaceDraft>>({})

  const savedDraft = { name: workspace.name, description: workspace.description ?? '' }
  const draft = draftById[workspace.id] ?? savedDraft
  const dirty =
    draft.name.trim() !== savedDraft.name || draft.description.trim() !== savedDraft.description
  const pendingInvites = invites.filter((invite) => invite.status === 'PENDING').length

  function setDraftField(field: keyof WorkspaceDraft, value: string) {
    setDraftById((prev) => ({ ...prev, [workspace.id]: { ...draft, [field]: value } }))
  }

  async function handleSave(event: FormEvent) {
    event.preventDefault()
    await onUpdateWorkspace(workspace.id, {
      name: draft.name.trim(),
      description: draft.description.trim(),
    })
  }

  return (
    <section aria-label={`${workspace.name} workspace`} className="flex min-w-0 flex-col gap-4">
      <Card as="section">
        <CardContent className="flex flex-col gap-4 p-5 sm:flex-row sm:items-start">
          <WorkspaceAvatar name={workspace.name} size="lg" />
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex min-w-0 items-center gap-2">
              <CardTitle className="truncate text-lg leading-snug">{workspace.name}</CardTitle>
              <Badge status="active" size="sm">
                Active
              </Badge>
            </div>
            <Text mono size="xs" tone="muted" truncate>
              {workspace.slug}
            </Text>
            {workspace.description && (
              <Text size="sm" tone="soft" leading="relaxed" className="mt-1 max-w-2xl">
                {workspace.description}
              </Text>
            )}
          </div>
          <dl className="grid shrink-0 grid-cols-3 gap-x-6 gap-y-1 sm:text-right">
            <Text as="dt" variant="eyebrow" className="order-1">
              Members
            </Text>
            <Text as="dd" mono size="sm" className="order-4">
              {members.length}
            </Text>
            <Text as="dt" variant="eyebrow" className="order-2">
              Pending
            </Text>
            <Text as="dd" mono size="sm" className="order-5">
              {pendingInvites}
            </Text>
            <Text as="dt" variant="eyebrow" className="order-3">
              Created
            </Text>
            <Text as="dd" mono size="sm" className="order-6 whitespace-nowrap">
              {formatDate(workspace.created_at)}
            </Text>
          </dl>
        </CardContent>
      </Card>

      <Tabs value={tab} onValueChange={(value) => setTab(value as PanelTab)}>
        <TabsList>
          <TabsTrigger value="members" className="gap-1.5">
            Members
            <Text as="span" mono size="xs" tone="muted">
              {members.length}
            </Text>
          </TabsTrigger>
          <TabsTrigger value="invites" className="gap-1.5">
            Invites
            <Text as="span" mono size="xs" tone="muted">
              {invites.length}
            </Text>
          </TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>

        <TabsContent value="members" className="mt-4">
          <Card as="section">
            <CardHeader
              action={
                <Button type="button" variant="outline" size="sm" onClick={() => setTab('invites')}>
                  <UserPlus aria-hidden="true" />
                  Invite
                </Button>
              }
            >
              <CardTitle>Team members</CardTitle>
              <CardDescription>
                Roles decide who can edit environments, run simulations and manage access.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <WorkspaceMembersTable
                members={members}
                workspaceId={workspace.id}
                onChangeMemberRole={onChangeMemberRole}
                onRemoveMember={onRemoveMember}
              />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="invites" className="mt-4">
          <WorkspaceInvitesCard
            invites={invites}
            workspaceId={workspace.id}
            onInviteMember={onInviteMember}
            onRevokeInvite={onRevokeInvite}
          />
        </TabsContent>

        <TabsContent value="settings" className="mt-4">
          <Card as="section">
            <form onSubmit={(event) => void handleSave(event)}>
              <CardHeader>
                <CardTitle>Workspace settings</CardTitle>
                <CardDescription>Name and description are shown to every member.</CardDescription>
              </CardHeader>
              <CardContent className="flex max-w-2xl flex-col gap-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <Input
                    label="Workspace name"
                    aria-label="Workspace name"
                    value={draft.name}
                    onChange={(e: ChangeEvent<HTMLInputElement>) =>
                      setDraftField('name', e.target.value)
                    }
                  />
                  <Input
                    label="Slug"
                    aria-label="Workspace slug"
                    hint="Set at creation; used in URLs."
                    value={workspace.slug}
                    readOnly
                    disabled
                  />
                </div>
                <Textarea
                  label="Description"
                  aria-label="Workspace description"
                  value={draft.description}
                  onChange={(e: ChangeEvent<HTMLTextAreaElement>) =>
                    setDraftField('description', e.target.value)
                  }
                  className="min-h-28"
                />
              </CardContent>
              <CardFooter className="justify-end gap-2">
                {dirty && (
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() =>
                      setDraftById((prev) => {
                        const next = { ...prev }
                        delete next[workspace.id]
                        return next
                      })
                    }
                  >
                    Discard
                  </Button>
                )}
                <Button type="submit" disabled={saving || !dirty || !draft.name.trim()} loading={saving}>
                  Save changes
                </Button>
              </CardFooter>
            </form>
          </Card>
        </TabsContent>
      </Tabs>
    </section>
  )
}
