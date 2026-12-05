'use client'

import { Trash2, Users } from '@/components/ui/solar-icons'
import {
  Avatar,
  Button,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { formatDate } from '@/lib/formatters'
import type { WorkspaceMember, WorkspaceRole } from '@/types/workspace'

export interface WorkspaceMembersTableProps {
  members: WorkspaceMember[]
  workspaceId: number
  onChangeMemberRole: (
    workspaceId: number,
    userId: number,
    role: WorkspaceRole,
  ) => void | Promise<void>
  onRemoveMember: (workspaceId: number, userId: number) => void | Promise<void>
}

const WORKSPACE_ROLES: WorkspaceRole[] = ['OWNER', 'ADMIN', 'MEMBER', 'VIEWER']

export function workspaceRoleLabel(role: WorkspaceRole): string {
  return role.charAt(0) + role.slice(1).toLowerCase()
}

function memberEmail(member: WorkspaceMember): string {
  return member.user_email ?? member.email ?? `User ${member.user_id}`
}

function memberName(member: WorkspaceMember): string {
  return member.user_name ?? member.name ?? 'Team member'
}

export function WorkspaceMembersTable({
  members,
  workspaceId,
  onChangeMemberRole,
  onRemoveMember,
}: WorkspaceMembersTableProps) {
  if (members.length === 0) {
    return (
      <EmptyState
        icon={<Users />}
        title="No members yet"
        description="Invite teammates to collaborate in this workspace."
      />
    )
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Member</TableHead>
          <TableHead className="w-36">Role</TableHead>
          <TableHead className="hidden w-32 sm:table-cell">Joined</TableHead>
          <TableHead className="w-14">
            <Text as="span" className="sr-only">
              Actions
            </Text>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {members.map((member) => {
          const email = memberEmail(member)
          const name = memberName(member)

          return (
            <TableRow key={member.id}>
              <TableCell>
                <div className="flex min-w-0 items-center gap-3">
                  <Avatar name={name} size="sm" />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <Text size="sm" weight="medium" leading="snug" truncate>
                      {name}
                    </Text>
                    <Text size="xs" tone="soft" truncate>
                      {email}
                    </Text>
                  </div>
                </div>
              </TableCell>
              <TableCell>
                <Select
                  value={member.role}
                  onValueChange={(role) => {
                    void onChangeMemberRole(workspaceId, member.user_id, role as WorkspaceRole)
                  }}
                >
                  <SelectTrigger
                    aria-label={`Role for ${email}`}
                    className="w-[7.5rem]"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {WORKSPACE_ROLES.map((role) => (
                      <SelectItem key={role} value={role}>
                        {workspaceRoleLabel(role)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </TableCell>
              <TableCell className="hidden sm:table-cell">
                <Text mono size="xs" tone="soft" className="whitespace-nowrap">
                  {formatDate(member.joined_at)}
                </Text>
              </TableCell>
              <TableCell className="text-right">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  className="text-(--text-soft) hover:text-(--danger-foreground)"
                  aria-label={`Remove ${email}`}
                  onClick={() => {
                    void onRemoveMember(workspaceId, member.user_id)
                  }}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
