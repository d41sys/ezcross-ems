export type WorkspaceRole = 'OWNER' | 'ADMIN' | 'MEMBER' | 'VIEWER'
type InviteStatus = 'PENDING' | 'ACCEPTED' | 'EXPIRED'

export interface Workspace {
  id: number
  name: string
  slug: string
  description: string | null
  owner_id: number
  created_at: string
  updated_at: string
  member_count?: number
}

export interface WorkspaceMember {
  id: number
  workspace_id: number
  user_id: number
  role: WorkspaceRole
  joined_at: string
  user_email?: string | null
  user_name?: string | null
  // Legacy aliases used by older client-only fixtures.
  email?: string
  name?: string
}

export interface WorkspaceInvite {
  id: number
  workspace_id: number
  email: string
  role: WorkspaceRole
  status: InviteStatus
  expires_at: string
  created_at: string
}
