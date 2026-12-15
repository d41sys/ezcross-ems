'use client'

import { startTransition, useEffect, useRef, useState } from 'react'
import { signOut } from 'next-auth/react'
import {
  ArrowRight,
  LogOut,
  Mail,
  Monitor,
  Moon,
  Palette,
  Shield,
  SlidersHorizontal,
  Sun,
  Trash2,
  User,
  Users,
  type LucideIcon,
} from '@/components/ui/solar-icons'

import {
  Alert,
  Avatar,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  EmptyState,
  Form,
  FormActions,
  FormSubmitButton,
  Input,
  Link,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  useToast,
} from '@/components/ui'
import { ConfigParamsSection } from '@/components/settings/config-params-section'
import {
  apiFetch,
  getWorkspaceInvites,
  getWorkspaces,
  resendWorkspaceInvite,
  revokeWorkspaceInvite,
  type WorkspaceInvite,
} from '@/lib/api'
import { formatDate } from '@/lib/formatters'
import { useTheme } from '@/components/providers/theme-provider'
import { useWorkspaceStore } from '@/stores/workspace-store'

export interface ISettingsClientProps {
  token: string
  user: { name: string; email: string }
  defaultTab?: SectionId
}

export type SectionId = 'profile' | 'appearance' | 'security' | 'workspace' | 'configuration'

const SECTIONS: { id: SectionId; label: string; icon: LucideIcon }[] = [
  { id: 'profile', label: 'Profile', icon: User },
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'security', label: 'Security', icon: Shield },
  { id: 'workspace', label: 'Workspace', icon: Users },
  { id: 'configuration', label: 'Configuration', icon: SlidersHorizontal },
]

type PasswordError = { field: 'new' | 'confirm'; message: string } | null

export function SettingsClient({ token, user, defaultTab = 'profile' }: ISettingsClientProps) {
  const { theme, setTheme, resolvedTheme } = useTheme()
  const { toast } = useToast()
  const { activeWorkspaceId, setActiveWorkspace, setWorkspaces } = useWorkspaceStore()
  const [activeSection, setActiveSection] = useState<SectionId>(defaultTab)
  const [name, setName] = useState(user.name)
  const [currentPw, setCurrentPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [confirmPw, setConfirmPw] = useState('')
  const [pwError, setPwError] = useState<PasswordError>(null)
  const [invites, setInvites] = useState<WorkspaceInvite[]>([])
  const [loadingInvites, setLoadingInvites] = useState(false)
  const [inviteError, setInviteError] = useState<string | null>(null)
  const [confirmRevokeAll, setConfirmRevokeAll] = useState(false)
  const [revokingAll, setRevokingAll] = useState(false)
  const tabsRootRef = useRef<HTMLDivElement>(null)

  async function handleSaveProfile() {
    try {
      await apiFetch('/auth/me', {
        method: 'PATCH',
        token,
        body: JSON.stringify({ name }),
      })
      toast('success', 'Profile updated successfully')
    } catch (error) {
      console.error('Profile update failed', error)
      toast('error', error instanceof Error ? error.message : 'Failed to update profile')
    }
  }

  async function handleChangePassword() {
    setPwError(null)
    if (newPw !== confirmPw) {
      setPwError({ field: 'confirm', message: 'Passwords do not match' })
      return
    }
    if (newPw.length < 8) {
      setPwError({ field: 'new', message: 'Password must be at least 8 characters' })
      return
    }
    try {
      await apiFetch('/auth/change-password', {
        method: 'POST',
        token,
        body: JSON.stringify({
          current_password: currentPw,
          new_password: newPw,
        }),
      })
      toast('success', 'Password changed successfully')
      setCurrentPw('')
      setNewPw('')
      setConfirmPw('')
    } catch (error) {
      console.error('Password change failed', error)
      toast('error', error instanceof Error ? error.message : 'Failed to change password')
    }
  }

  useEffect(() => {
    let ignore = false

    async function loadInvites() {
      if (!token) return
      let resolvedWorkspaceId = activeWorkspaceId

      // Reconcile persisted/default workspace id against live workspaces before querying workspace-scoped endpoints.
      if (setWorkspaces && setActiveWorkspace) {
        try {
          const list = await getWorkspaces(token)
          if (ignore) return
          setWorkspaces(list)
          const matchesActive = resolvedWorkspaceId !== null && list.some((w) => w.id === resolvedWorkspaceId)
          if (!matchesActive) {
            resolvedWorkspaceId = list[0]?.id ?? null
            if (resolvedWorkspaceId !== null) setActiveWorkspace(resolvedWorkspaceId)
          }
        } catch {
          // Fall back to activeWorkspaceId if listing workspaces fails.
        }
      }

      if (!resolvedWorkspaceId) return
      setLoadingInvites(true)
      setInviteError(null)
      try {
        const data = await getWorkspaceInvites(token, resolvedWorkspaceId)
        if (!ignore) {
          startTransition(() => {
            setInvites(data.filter((invite) => invite.status === 'PENDING'))
            setLoadingInvites(false)
          })
        }
      } catch (error) {
        if (!ignore) {
          startTransition(() => {
            setInviteError(error instanceof Error ? error.message : 'Failed to load invites')
            setLoadingInvites(false)
          })
        }
      }
    }

    void loadInvites()

    return () => {
      ignore = true
    }
  }, [activeWorkspaceId, setActiveWorkspace, setWorkspaces, token])

  function handleSelectChange(next: SectionId) {
    const trigger = tabsRootRef.current?.querySelector<HTMLElement>(
      `[data-slot=tabs-trigger][data-value="${next}"]`
    )
    if (trigger) {
      trigger.click()
    }
    setActiveSection(next)
  }

  async function handleRevokeInvite(inviteId: number) {
    if (!activeWorkspaceId || !token) return
    try {
      await revokeWorkspaceInvite(token, activeWorkspaceId, inviteId)
      setInvites((prev) => prev.filter((invite) => invite.id !== inviteId))
      toast('success', 'Invite revoked')
    } catch (error) {
      console.error('Invite revoke failed', error)
      toast('error', error instanceof Error ? error.message : 'Failed to revoke invite')
    }
  }

  async function handleRevokeAllInvites() {
    if (!activeWorkspaceId || !token) return
    setRevokingAll(true)
    const results = await Promise.allSettled(
      invites.map((invite) => revokeWorkspaceInvite(token, activeWorkspaceId, invite.id)),
    )
    const revokedIds = new Set(
      invites.filter((_, index) => results[index].status === 'fulfilled').map((invite) => invite.id),
    )
    const failed = results.length - revokedIds.size
    setInvites((prev) => prev.filter((invite) => !revokedIds.has(invite.id)))
    setRevokingAll(false)
    setConfirmRevokeAll(false)
    if (failed > 0) {
      toast('error', `${failed} invite${failed === 1 ? '' : 's'} could not be revoked`)
    } else {
      toast('success', 'All pending invites revoked')
    }
  }

  async function handleResendInvite(inviteId: number) {
    if (!activeWorkspaceId || !token) return
    try {
      await resendWorkspaceInvite(token, activeWorkspaceId, inviteId)
      toast('success', 'Invite resent')
    } catch (error) {
      console.error('Invite resend failed', error)
      toast('error', error instanceof Error ? error.message : 'Failed to resend invite')
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Settings"
        description="Manage your profile, display preferences, credentials, and workspace configuration."
      />

      <Tabs
        ref={tabsRootRef}
        value={activeSection}
        onValueChange={(value) => setActiveSection(value as SectionId)}
        orientation="vertical"
        className="grid gap-6 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-12"
      >
        {/* ── Section nav: Select on mobile, vertical TabsList on desktop ── */}
        <nav aria-label="Settings sections" className="lg:sticky lg:top-6 lg:self-start">
          <div className="lg:hidden">
            <Select value={activeSection} onValueChange={(value) => handleSelectChange(value as SectionId)}>
              <SelectTrigger aria-label="Settings section" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SECTIONS.map((section) => (
                  <SelectItem key={section.id} value={section.id}>
                    {section.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <TabsList
            className="hidden lg:flex"
            aria-label="Settings sections"
          >
            {SECTIONS.map((section) => {
              return (
                <TabsTrigger
                  key={section.id}
                  value={section.id}
                  icon={section.icon}
                  className="gap-2.5"
                >
                  <Text as="span" variant="inherit" truncate className="flex-1">
                    {section.label}
                  </Text>
                  {section.id === 'workspace' && invites.length > 0 && (
                    <Badge variant="neutral" size="xs" mono>
                      {invites.length}
                    </Badge>
                  )}
                </TabsTrigger>
              )
            })}
          </TabsList>
        </nav>

        {/* ── Content column ── */}
        <div className="min-w-0">
          <TabsContent value="profile" className="mt-0">
            <Card as="section" aria-label="Profile">
              <CardHeader>
                <CardTitle>Profile</CardTitle>
                <CardDescription>Your display name and sign-in email.</CardDescription>
              </CardHeader>
              <CardContent>
                <Form onSubmit={handleSaveProfile} className="gap-4">
                  <div className="flex min-w-0 items-center gap-3">
                    <Avatar name={name || user.email} size="lg" />
                    <div className="min-w-0">
                      <Text weight="medium" leading="snug" truncate>
                        {name || 'User'}
                      </Text>
                      <Text size="sm" tone="muted" truncate>
                        {user.email}
                      </Text>
                    </div>
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Input
                      id="name"
                      label="Name"
                      autoComplete="name"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                    <Input
                      id="email"
                      label="Email"
                      type="email"
                      value={user.email}
                      hint="Used to sign in; it can't be changed here."
                      disabled
                    />
                  </div>
                  <FormActions>
                    <FormSubmitButton>Save profile</FormSubmitButton>
                  </FormActions>
                </Form>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="appearance" className="mt-0">
            <Card as="section" aria-label="Appearance">
              <CardHeader>
                <CardTitle>Appearance</CardTitle>
                <CardDescription>Choose how DigiRES looks on this device.</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="min-w-0">
                    <Text size="sm" weight="medium">
                      Theme
                    </Text>
                    <Text size="xs" tone="muted">
                      Currently {resolvedTheme}
                    </Text>
                  </div>
                  <ToggleGroup
                    type="single"
                    size="sm"
                    value={theme}
                    onValueChange={(v) => v && setTheme(v as 'light' | 'dark' | 'system')}
                    aria-label="Colour scheme"
                  >
                    <ToggleGroupItem value="light">
                      <Sun aria-hidden="true" />
                      Light
                    </ToggleGroupItem>
                    <ToggleGroupItem value="dark">
                      <Moon aria-hidden="true" />
                      Dark
                    </ToggleGroupItem>
                    <ToggleGroupItem value="system">
                      <Monitor aria-hidden="true" />
                      System
                    </ToggleGroupItem>
                  </ToggleGroup>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="security" className="mt-0 flex flex-col gap-6">
            <Card as="section" aria-label="Security">
              <CardHeader>
                <CardTitle>Security</CardTitle>
                <CardDescription>
                  Change your password. New passwords need at least 8 characters.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Form onSubmit={handleChangePassword} className="gap-4">
                  <Input
                    id="current-pw"
                    label="Current password"
                    type="password"
                    autoComplete="current-password"
                    required
                    value={currentPw}
                    onChange={(event) => setCurrentPw(event.target.value)}
                  />
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Input
                      id="new-pw"
                      label="New password"
                      type="password"
                      autoComplete="new-password"
                      required
                      minLength={8}
                      value={newPw}
                      error={pwError?.field === 'new' ? pwError.message : undefined}
                      onChange={(event) => setNewPw(event.target.value)}
                    />
                    <Input
                      id="confirm-pw"
                      label="Confirm new password"
                      type="password"
                      autoComplete="new-password"
                      required
                      value={confirmPw}
                      error={pwError?.field === 'confirm' ? pwError.message : undefined}
                      onChange={(event) => setConfirmPw(event.target.value)}
                    />
                  </div>
                  <FormActions>
                    <FormSubmitButton>Change password</FormSubmitButton>
                  </FormActions>
                </Form>
              </CardContent>
            </Card>

            <Card as="section" aria-label="API Tokens & Webhooks">
              <CardHeader>
                <CardTitle>API Tokens &amp; Webhooks</CardTitle>
                <CardDescription>
                  Mint Personal Access Tokens for machine clients and configure HMAC-SHA256 signed outbound webhooks.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <Text size="sm" weight="medium">
                      Developer integrations
                    </Text>
                    <Text size="xs" tone="muted" leading="relaxed">
                      Create scoped Bearer tokens, inspect webhook delivery logs, and send signed test pings.
                    </Text>
                  </div>
                  <Button asChild variant="outline" size="sm">
                    <Link href="/dashboard/integrations" animation="none">
                      Manage integrations
                      <ArrowRight aria-hidden="true" />
                    </Link>
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card as="section" aria-label="Session">
              <CardHeader>
                <CardTitle>Session</CardTitle>
                <CardDescription>Sign out of your account on this device.</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <Text size="sm" weight="medium">
                      Sign out
                    </Text>
                    <Text size="xs" tone="muted" leading="relaxed">
                      End your active session on this browser.
                    </Text>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void signOut({ redirectTo: '/auth/login' })}
                  >
                    <LogOut aria-hidden="true" />
                    Sign out
                  </Button>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="workspace" className="mt-0 flex flex-col gap-6">
            <Card as="section" aria-label="Pending invites">
              <CardHeader>
                <CardTitle>Pending invites</CardTitle>
                <CardDescription>
                  Invitations to the active workspace that haven&apos;t been accepted yet.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {activeWorkspaceId == null ? (
                  <EmptyState
                    variant="plain"
                    size="compact"
                    icon={<Users className="size-5 text-(--text-muted)" aria-hidden="true" />}
                    title="No workspace selected"
                    description="Select a workspace to manage its invitations."
                  />
                ) : (
                  <>
                    {loadingInvites && <Spinner label="Loading invites…" />}
                    {inviteError && <Alert variant="danger" description={inviteError} />}
                    {!loadingInvites && invites.length === 0 && !inviteError && (
                      <EmptyState
                        variant="plain"
                        size="compact"
                        icon={<Mail className="size-5 text-(--text-muted)" aria-hidden="true" />}
                        title="No pending invites"
                        description="Invite teammates from the Workspaces page."
                      />
                    )}
                    {!loadingInvites && invites.length > 0 && (
                      <div className="divide-y divide-(--border-subtle)">
                        {invites.map((invite) => (
                          <div
                            key={invite.id}
                            className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 py-3 first:pt-0 last:pb-0"
                          >
                            <div className="min-w-0 flex-1 basis-48">
                              <Text size="sm" weight="medium" truncate>
                                {invite.email}
                              </Text>
                              <Text size="xs" tone="muted" truncate>
                                <Text as="span" size="xs" tone="muted" className="capitalize">
                                  {invite.role.toLowerCase()}
                                </Text>
                                {' · invited '}
                                <Text as="span" mono size="xs" tone="muted">
                                  {formatDate(invite.created_at)}
                                </Text>
                              </Text>
                            </div>
                            <div className="flex shrink-0 items-center gap-1">
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                onClick={() => void handleResendInvite(invite.id)}
                              >
                                Resend
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                className="hover:text-(--danger-foreground)"
                                aria-label={`Revoke invite for ${invite.email}`}
                                onClick={() => void handleRevokeInvite(invite.id)}
                              >
                                <Trash2 className="size-4" aria-hidden="true" />
                              </Button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </CardContent>
            </Card>

            <Card as="section" aria-label="Danger zone">
              <CardHeader>
                <CardTitle className="text-(--danger-foreground)">Danger zone</CardTitle>
                <CardDescription>These actions take effect immediately.</CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-4">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <Text size="sm" weight="medium">
                      Revoke all pending invites
                    </Text>
                    <Text size="xs" tone="muted" leading="relaxed">
                      Cancels every open invitation to the active workspace.
                    </Text>
                  </div>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    disabled={activeWorkspaceId == null || invites.length === 0}
                    onClick={() => setConfirmRevokeAll(true)}
                  >
                    <Trash2 aria-hidden="true" />
                    Revoke all
                  </Button>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="configuration" className="mt-0">
            <ConfigParamsSection
              token={token}
              workspaceId={activeWorkspaceId}
            />
          </TabsContent>
        </div>
      </Tabs>

      <ConfirmDialog
        open={confirmRevokeAll}
        onOpenChange={setConfirmRevokeAll}
        title="Revoke all pending invites?"
        description={`${invites.length} invitation${invites.length === 1 ? '' : 's'} will stop working. You can invite people again from the Workspaces page.`}
        confirmLabel="Revoke all"
        confirmLoading={revokingAll}
        onConfirm={() => void handleRevokeAllInvites()}
      />
    </div>
  )
}
