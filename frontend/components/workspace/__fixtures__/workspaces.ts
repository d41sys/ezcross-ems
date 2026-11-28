import type { Workspace, WorkspaceInvite, WorkspaceMember } from '@/types/workspace'
import { useWorkspaceStore } from '@/stores/workspace-store'

export const workspacesFixture: Workspace[] = [
  {
    id: 1,
    name: 'Utrecht Energiecoöperatie',
    slug: 'utrecht-energiecooperatie',
    description: 'Leidsche Rijn LEC — 1.2 MWp rooftop PV, 2.4 MWh BESS, 180 heat pumps.',
    owner_id: 1,
    created_at: '2026-02-11T09:14:00Z',
    updated_at: '2026-09-18T15:42:00Z',
    member_count: 6,
  },
  {
    id: 2,
    name: 'Malmö Hyllie District',
    slug: 'malmo-hyllie',
    description: 'District heating flexibility pilot with 3.5 MW heat pump cluster (SE4).',
    owner_id: 1,
    created_at: '2026-03-02T08:00:00Z',
    updated_at: '2026-09-20T10:05:00Z',
    member_count: 4,
  },
  {
    id: 3,
    name: 'Gent Oude Dokken',
    slug: 'gent-oude-dokken',
    description: 'BE mixed-use community: 640 kWp PV, EV charging hub, Elia FCR bids.',
    owner_id: 2,
    created_at: '2026-05-19T12:30:00Z',
    updated_at: '2026-09-21T07:48:00Z',
    member_count: 9,
  },
]

export const membersFixture: WorkspaceMember[] = [
  { id: 11, workspace_id: 1, user_id: 1, role: 'OWNER', joined_at: '2026-02-11T09:14:00Z', user_name: 'Demo Planner', user_email: 'demo@digires.eu' },
  { id: 12, workspace_id: 1, user_id: 4, role: 'ADMIN', joined_at: '2026-02-14T10:20:00Z', user_name: 'Sanne de Vries', user_email: 'sanne@energiecooperatie-utrecht.nl' },
  { id: 13, workspace_id: 1, user_id: 7, role: 'MEMBER', joined_at: '2026-04-03T13:05:00Z', user_name: 'Erik Lindqvist', user_email: 'erik.lindqvist@malmo-energi.se' },
  { id: 14, workspace_id: 1, user_id: 9, role: 'VIEWER', joined_at: '2026-07-22T08:45:00Z', user_name: 'Lotte Peeters', user_email: 'lotte.peeters@gent.be' },
]

export const invitesFixture: WorkspaceInvite[] = [
  { id: 31, workspace_id: 1, email: 'grid.ops@stedin.nl', role: 'MEMBER', status: 'PENDING', expires_at: '2026-09-30T00:00:00Z', created_at: '2026-09-16T11:00:00Z' },
  { id: 32, workspace_id: 1, email: 'analyst@tennet.eu', role: 'VIEWER', status: 'EXPIRED', expires_at: '2026-08-01T00:00:00Z', created_at: '2026-07-18T09:00:00Z' },
]

/** Seed the persisted workspace store; returns a restore function for `beforeEach`. */
export function seedWorkspaceStore(workspaces: Workspace[] = workspacesFixture, activeWorkspaceId: number | null = 1) {
  const previous = useWorkspaceStore.getState()
  useWorkspaceStore.setState({ workspaces, activeWorkspaceId })
  return () => {
    useWorkspaceStore.setState({
      workspaces: previous.workspaces,
      activeWorkspaceId: previous.activeWorkspaceId,
    })
  }
}
