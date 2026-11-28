import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { SettingsClient } from '@/components/settings/settings-client'
import { apiFetch, getWorkspaceInvites, revokeWorkspaceInvite } from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import type { WorkspaceInvite } from '@/lib/api'

const setTheme = vi.fn()
const toast = vi.fn()

vi.mock('@/components/providers/theme-provider', () => ({
  useTheme: () => ({ theme: 'system', resolvedTheme: 'light', setTheme }),
}))

vi.mock('@/components/ui', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useToast: () => ({ toast }),
}))

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => ({ activeWorkspaceId: 1 }),
}))

vi.mock('@/components/settings/config-params-section', () => ({
  ConfigParamsSection: () => <div data-testid="config-params-section">Configuration parameters content</div>,
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof ApiModule>()
  return {
    ...actual,
    apiFetch: vi.fn(),
    getWorkspaceInvites: vi.fn(async () => []),
    resendWorkspaceInvite: vi.fn(),
    revokeWorkspaceInvite: vi.fn(),
  }
})

describe('SettingsClient', () => {
  it('renders tab rail with Profile active and switches tabs', () => {
    render(<SettingsClient token="token" user={{ name: 'Daisy', email: 'demo@digires.eu' }} />)

    expect(screen.getByRole('region', { name: 'Profile' })).toBeInTheDocument()
    expect(screen.getByLabelText('Name')).toHaveValue('Daisy')

    const nav = screen.getByRole('navigation', { name: 'Settings sections' })
    for (const label of ['Profile', 'Appearance', 'Security', 'Workspace', 'Configuration']) {
      expect(within(nav).getByRole('tab', { name: new RegExp(label) })).toBeInTheDocument()
    }

    // Switch to Security tab
    fireEvent.mouseDown(within(nav).getByRole('tab', { name: /security/i }))
    expect(screen.getByRole('region', { name: 'Security' })).toBeInTheDocument()
    expect(screen.getByLabelText('Current Password')).toBeInTheDocument()

    // Switch to Configuration tab
    fireEvent.mouseDown(within(nav).getByRole('tab', { name: /configuration/i }))
    expect(screen.getByTestId('config-params-section')).toBeInTheDocument()
  })

  it('revokes every pending invite from the danger zone in workspace tab', async () => {
    vi.mocked(getWorkspaceInvites).mockResolvedValue([
      { id: 1, workspace_id: 1, email: 'a@x.eu', role: 'VIEWER', status: 'PENDING', expires_at: '2026-10-01T00:00:00Z', created_at: '2026-09-01T00:00:00Z' },
      { id: 2, workspace_id: 1, email: 'b@x.eu', role: 'MEMBER', status: 'PENDING', expires_at: '2026-10-01T00:00:00Z', created_at: '2026-09-01T00:00:00Z' },
    ] satisfies WorkspaceInvite[])
    vi.mocked(revokeWorkspaceInvite).mockResolvedValue(null)
    render(<SettingsClient token="token" user={{ name: 'Daisy', email: 'demo@digires.eu' }} defaultTab="workspace" />)

    expect(await screen.findByText('b@x.eu')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Revoke all' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Revoke all' }))

    await waitFor(() => expect(screen.queryByText('b@x.eu')).not.toBeInTheDocument())
    expect(revokeWorkspaceInvite).toHaveBeenCalledWith('token', 1, 1)
    expect(revokeWorkspaceInvite).toHaveBeenCalledWith('token', 1, 2)
    expect(toast).toHaveBeenCalledWith('success', 'All pending invites revoked')
  })

  it('keeps profile saving behavior in the account panel', async () => {
    vi.mocked(apiFetch).mockResolvedValue({})
    render(<SettingsClient token="token" user={{ name: 'Daisy', email: 'demo@digires.eu' }} />)

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Daisy Smith' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))

    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledWith('/auth/me', {
        method: 'PATCH',
        token: 'token',
        body: JSON.stringify({ name: 'Daisy Smith' }),
      })
    })
  })
})
