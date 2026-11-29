import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { SettingsClient, type SectionId } from './settings-client'
import { ConfigParamsSection } from './config-params-section'
import { configApi } from './__fixtures__/config-params'
import { invitesFixture, seedWorkspaceStore } from '../workspace/__fixtures__/workspaces'

const pendingInvites = [
  ...invitesFixture,
  {
    id: 33,
    workspace_id: 1,
    email: 'sustainability@leidscherijn.nl',
    role: 'VIEWER' as const,
    status: 'PENDING' as const,
    expires_at: '2026-10-02T00:00:00Z',
    created_at: '2026-09-19T08:30:00Z',
  },
]

const settingsApi = {
  '/invites': pendingInvites,
  ...configApi(),
  '/auth/me': { id: 1, email: 'demo@digires.eu', name: 'Demo Planner' },
  '/auth/change-password': { status: 204, body: null },
}

const meta: Meta = {
  title: 'Features/Settings',
  parameters: {
    layout: 'fullscreen',
    mockApi: settingsApi,
  },
  beforeEach: () => seedWorkspaceStore(),
}

export default meta
type Story = StoryObj

function SettingsPage({ defaultTab }: { defaultTab?: SectionId }) {
  return (
    <div className="min-h-screen bg-(--page-bg) p-6 lg:p-10">
      <SettingsClient
        token="storybook-token"
        user={{ name: 'Demo Planner', email: 'demo@digires.eu' }}
        defaultTab={defaultTab}
      />
    </div>
  )
}

export const Overview: Story = {
  render: () => (
    <div className="mx-auto min-h-screen max-w-6xl space-y-12 bg-(--page-bg) p-6 lg:p-10">
      <div className="space-y-1">
        <Text variant="eyebrow" tone="muted">
          Feature Overview
        </Text>
        <Text as="h1" variant="display" weight="bold">
          Settings &amp; Configuration
        </Text>
        <Text tone="soft" size="sm">
          Account preferences, security controls, pending team invitations and workspace configuration parameters.
        </Text>
      </div>

      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">
            Settings page
          </Text>
          <Text size="xs" tone="muted">
            Vertical tab rail on the left (a Select below lg) driving direction-aware animated tabs, danger zone in relevant tab.
          </Text>
        </div>
        <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg) p-6">
          <SettingsClient token="storybook-token" user={{ name: 'Demo Planner', email: 'demo@digires.eu' }} />
        </div>
      </section>

      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">
            Configuration parameters — no workspace
          </Text>
          <Text size="xs" tone="muted">
            Without an active workspace the section shows its empty state.
          </Text>
        </div>
        <div className="max-w-4xl">
          <ConfigParamsSection token="storybook-token" workspaceId={null} />
        </div>
      </section>
    </div>
  ),
}

/** Tab switch: the tab trigger (or the mobile Select) switches tabs and marks it selected. */
export const SectionNav: Story = {
  render: () => <SettingsPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const tab = canvas.queryByRole('tab', { name: /security/i })
    if (tab && tab.checkVisibility()) {
      await userEvent.click(tab)
      await waitFor(() => expect(tab).toHaveAttribute('aria-selected', 'true'))
      await expect(await canvas.findByLabelText('Current password')).toBeVisible()
    } else {
      const select = canvas.getByRole('combobox', { name: /settings section/i })
      await userEvent.click(select)
      await userEvent.click(await within(canvasElement.ownerDocument.body).findByRole('option', { name: 'Security' }))
      await waitFor(() => expect(select).toHaveTextContent('Security'))
      await expect(await canvas.findByLabelText('Current password')).toBeVisible()
    }
  },
}

/** Mismatched passwords show the inline validation error on the confirm field. */
export const PasswordMismatch: Story = {
  render: () => <SettingsPage defaultTab="security" />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByLabelText('Current password'), 'demo1234')
    await userEvent.type(canvas.getByLabelText('New password'), 'flexibility-2030')
    await userEvent.type(canvas.getByLabelText('Confirm new password'), 'flexibility-2031')
    await userEvent.click(canvas.getByRole('button', { name: /change password/i }))
    await expect(await canvas.findByText('Passwords do not match')).toBeVisible()
  },
}

/** Pending (non-expired) invites of the active workspace. */
export const WorkspaceInvites: Story = {
  render: () => <SettingsPage defaultTab="workspace" />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('grid.ops@stedin.nl')).toBeInTheDocument()
    await expect(canvas.getByText('sustainability@leidscherijn.nl')).toBeInTheDocument()
    await expect(canvas.queryByText('analyst@tennet.eu')).not.toBeInTheDocument()
  },
}

export const WorkspaceInvitesError: Story = {
  render: () => <SettingsPage defaultTab="workspace" />,
  parameters: {
    mockApi: {
      '/invites': { status: 403, body: { detail: 'Only admins can view invites' } },
      ...configApi(),
    },
  },
  play: async ({ canvasElement }) => {
    const invites = within(await within(canvasElement).findByRole('region', { name: 'Pending invites' }))
    await expect(await invites.findByRole('alert')).toBeInTheDocument()
  },
}

/** No active workspace: invites and config sections both show their empty state. */
export const NoActiveWorkspace: Story = {
  render: () => <SettingsPage defaultTab="workspace" />,
  beforeEach: () => seedWorkspaceStore([], null),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('No workspace selected')).toBeInTheDocument()
    await expect(canvas.getByRole('button', { name: /revoke all/i })).toBeDisabled()
  },
}

/** Danger zone: revoke every pending invite after confirming. */
export const RevokeAllInvites: Story = {
  render: () => <SettingsPage defaultTab="workspace" />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('grid.ops@stedin.nl')
    await userEvent.click(canvas.getByRole('button', { name: /revoke all/i }))
    const dialog = within(await within(canvasElement.ownerDocument.body).findByRole('dialog'))
    await userEvent.click(dialog.getByRole('button', { name: /revoke all/i }))
    await waitFor(() => expect(canvas.queryByText('grid.ops@stedin.nl')).not.toBeInTheDocument())
    await expect(await canvas.findByText('No pending invites')).toBeInTheDocument()
  },
}

/** Namespace filter narrows the overrides table (replaces the former grouped "all expanded" view). */
export const ConfigNamespaceFilter: Story = {
  render: () => (
    <div className="max-w-4xl p-6">
      <ConfigParamsSection token="storybook-token" workspaceId={1} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('combobox', { name: /filter by namespace/i }))
    await userEvent.click(await within(canvasElement.ownerDocument.body).findByRole('option', { name: 'grid' }))
    await expect(await canvas.findByText('connection_limit_kw')).toBeInTheDocument()
    await waitFor(() => expect(canvas.queryByText('capex_pv_eur_per_kwp')).not.toBeInTheDocument())
  },
}

/** Inline edit of a numeric override. */
export const ConfigEditing: Story = {
  render: () => (
    <div className="max-w-4xl p-6">
      <ConfigParamsSection token="storybook-token" workspaceId={1} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: /edit capex_pv_eur_per_kwp/i }))
    await expect(await canvas.findByRole('spinbutton', { name: /edit capex_pv_eur_per_kwp/i })).toHaveValue(780)
  },
}
