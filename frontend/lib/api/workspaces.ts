import { apiFetch } from '@/lib/api/core'
import type {
  Workspace,
  WorkspaceMember,
  WorkspaceInvite,
  WorkspaceRole,
} from '@/types/workspace'

export type { Workspace, WorkspaceMember, WorkspaceInvite, WorkspaceRole }

export function getWorkspaces(token: string): Promise<Workspace[]> {
  return apiFetch<Workspace[]>('/workspaces', { token, cache: 'no-store' })
}

export function getWorkspace(token: string, id: number): Promise<Workspace> {
  return apiFetch<Workspace>(`/workspaces/${id}`, { token, cache: 'no-store' })
}

export interface WorkspaceCreate {
  name: string
  description?: string | null
}

export function createWorkspace(token: string, data: WorkspaceCreate): Promise<Workspace> {
  return apiFetch<Workspace>('/workspaces', {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export function updateWorkspace(token: string, id: number, data: Partial<WorkspaceCreate>): Promise<Workspace> {
  return apiFetch<Workspace>(`/workspaces/${id}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(data),
  })
}

export function deleteWorkspace(token: string, id: number): Promise<null> {
  return apiFetch<null>(`/workspaces/${id}`, { method: 'DELETE', token })
}

// ─── Workspace Members API ───────────────────────────────────────────────────

export function getWorkspaceMembers(token: string, workspaceId: number): Promise<WorkspaceMember[]> {
  return apiFetch<WorkspaceMember[]>(`/workspaces/${workspaceId}/members`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}

export function updateWorkspaceMember(
  token: string,
  workspaceId: number,
  userId: number,
  role: WorkspaceRole,
): Promise<WorkspaceMember> {
  return apiFetch<WorkspaceMember>(`/workspaces/${workspaceId}/members/${userId}`, {
    method: 'PATCH',
    token,
    workspaceId,
    body: JSON.stringify({ role }),
  })
}

export function removeWorkspaceMember(token: string, workspaceId: number, userId: number): Promise<null> {
  return apiFetch<null>(`/workspaces/${workspaceId}/members/${userId}`, {
    method: 'DELETE',
    token,
    workspaceId,
  })
}

// ─── Workspace Invites API ───────────────────────────────────────────────────

export interface InviteCreate {
  email: string
  role: WorkspaceRole
}

export function getWorkspaceInvites(token: string, workspaceId: number): Promise<WorkspaceInvite[]> {
  return apiFetch<WorkspaceInvite[]>(`/workspaces/${workspaceId}/invites`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}

export function createWorkspaceInvite(
  token: string,
  workspaceId: number,
  data: InviteCreate,
): Promise<WorkspaceInvite> {
  return apiFetch<WorkspaceInvite>(`/workspaces/${workspaceId}/invites`, {
    method: 'POST',
    token,
    workspaceId,
    body: JSON.stringify(data),
  })
}

export function revokeWorkspaceInvite(token: string, workspaceId: number, inviteId: number): Promise<null> {
  return apiFetch<null>(`/workspaces/${workspaceId}/invites/${inviteId}`, {
    method: 'DELETE',
    token,
    workspaceId,
  })
}

export function resendWorkspaceInvite(
  token: string,
  workspaceId: number,
  inviteId: number,
): Promise<WorkspaceInvite> {
  return apiFetch<WorkspaceInvite>(`/workspaces/${workspaceId}/invites/${inviteId}/resend`, {
    method: 'POST',
    token,
    workspaceId,
  })
}

export function acceptInvite(token: string, inviteToken: string): Promise<{ message: string }> {
  return apiFetch<{ message: string }>(`/invites/${encodeURIComponent(inviteToken)}/accept`, {
    method: 'POST',
    token,
  })
}
