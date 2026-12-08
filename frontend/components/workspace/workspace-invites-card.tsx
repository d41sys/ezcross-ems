'use client'

import { useState, type ChangeEvent, type FormEvent } from 'react'
import { Mail, MailPlus, Trash2 } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { formatDate } from '@/lib/formatters'
import type { WorkspaceInvite, WorkspaceRole } from '@/types/workspace'
import { workspaceRoleLabel } from './workspace-members-table'

export interface WorkspaceInvitesCardProps {
  invites: WorkspaceInvite[]
  workspaceId: number
  onInviteMember: (
    workspaceId: number,
    data: { email: string; role: WorkspaceRole },
  ) => void | Promise<void>
  onRevokeInvite: (workspaceId: number, inviteId: number) => void | Promise<void>
}

const INVITE_ROLES: WorkspaceRole[] = ['ADMIN', 'MEMBER', 'VIEWER']

export function WorkspaceInvitesCard({
  invites,
  workspaceId,
  onInviteMember,
  onRevokeInvite,
}: WorkspaceInvitesCardProps) {
  const [draft, setDraft] = useState<{ email: string; role: WorkspaceRole }>({
    email: '',
    role: 'MEMBER',
  })
  const [sending, setSending] = useState(false)

  async function handleSendInvite(event?: FormEvent) {
    event?.preventDefault()
    if (!draft.email.trim() || sending) return
    setSending(true)
    try {
      await onInviteMember(workspaceId, {
        email: draft.email.trim(),
        role: draft.role,
      })
      setDraft({ email: '', role: 'MEMBER' })
    } catch {
      // The page shows the error; keep the typed email so the user can retry.
    } finally {
      setSending(false)
    }
  }

  return (
    <Card as="section">
      <CardHeader>
        <CardTitle>Invite teammates</CardTitle>
        <CardDescription>
          Invitees get an email link and join with the role you pick. Links expire after 7 days.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        <form
          onSubmit={(event) => void handleSendInvite(event)}
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
        >
          <div className="flex-1">
            <Input
              label="Email address"
              type="email"
              autoComplete="email"
              placeholder="name@example.com"
              value={draft.email}
              onChange={(e: ChangeEvent<HTMLInputElement>) =>
                setDraft((prev) => ({ ...prev, email: e.target.value }))
              }
              className="h-8 rounded-[7px] text-xs"
            />
          </div>
          <div className="flex flex-col gap-1.5 sm:w-36">
            <FieldLabel htmlFor="invite-role-select">
              <Text as="span" size="sm" weight="medium" tone="default">
                Role
              </Text>
            </FieldLabel>
            <Select
              value={draft.role}
              onValueChange={(role) => setDraft((prev) => ({ ...prev, role: role as WorkspaceRole }))}
            >
              <SelectTrigger id="invite-role-select" aria-label="Invite role" className="h-8 rounded-[7px] text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {INVITE_ROLES.map((role) => (
                  <SelectItem key={role} value={role} className="text-xs">
                    {workspaceRoleLabel(role)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button type="submit" size="sm" className="h-8 shrink-0 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5" disabled={!draft.email.trim() || sending}>
            <MailPlus aria-hidden="true" />
            Send invite
          </Button>
        </form>

        <Separator />

        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <Text variant="eyebrow">Sent invites</Text>
            <Text as="span" mono size="xs" tone="muted">
              {invites.length}
            </Text>
          </div>
          {invites.length === 0 ? (
            <EmptyState
              variant="plain"
              size="compact"
              icon={<Mail />}
              title="No invites sent"
              description="Invites you send appear here until they are accepted."
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Email</TableHead>
                  <TableHead className="w-24">Role</TableHead>
                  <TableHead className="w-28">Status</TableHead>
                  <TableHead className="hidden w-32 sm:table-cell">Expires</TableHead>
                  <TableHead className="w-14">
                    <Text as="span" className="sr-only">
                      Actions
                    </Text>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {invites.map((invite) => (
                  <TableRow key={invite.id}>
                    <TableCell>
                      <Text size="sm" weight="medium" truncate>
                        {invite.email}
                      </Text>
                    </TableCell>
                    <TableCell>
                      <Text size="sm" tone="soft">
                        {workspaceRoleLabel(invite.role)}
                      </Text>
                    </TableCell>
                    <TableCell>
                      <Badge
                        status={invite.status.toLowerCase()}
                        variant={invite.status === 'EXPIRED' ? 'warning' : undefined}
                        size="sm"
                      />
                    </TableCell>
                    <TableCell className="hidden sm:table-cell">
                      <Text mono size="xs" tone="soft" className="whitespace-nowrap">
                        {formatDate(invite.expires_at)}
                      </Text>
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        className="text-(--text-soft) hover:text-(--danger-foreground)"
                        aria-label={`Revoke invite for ${invite.email}`}
                        onClick={() => void onRevokeInvite(workspaceId, invite.id)}
                      >
                        <Trash2 aria-hidden="true" />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
