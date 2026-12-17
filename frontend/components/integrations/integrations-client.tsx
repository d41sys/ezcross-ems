'use client'

import { startTransition, useCallback, useEffect, useState } from 'react'
import {
  Check,
  Copy,
  Globe,
  History,
  Play,
  Plus,
  Shield,
  Trash2,
} from '@/components/ui/solar-icons'

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Checkbox,
  ConfirmDialog,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  useToast,
} from '@/components/ui'
import {
  PAT_SCOPES,
  WEBHOOK_EVENTS,
  createPersonalAccessToken,
  createWebhook,
  deleteWebhook,
  listPersonalAccessTokens,
  listWebhookDeliveries,
  listWebhooks,
  revokePersonalAccessToken,
  testWebhook,
  updateWebhook,
  type PatScope,
  type PersonalAccessToken,
  type PersonalAccessTokenCreated,
  type WebhookDelivery,
  type WebhookSubscription,
  type WebhookSubscriptionCreated,
} from '@/lib/api'
import { formatDate } from '@/lib/formatters'
import { useWorkspaceStore } from '@/stores/workspace-store'

export interface IntegrationsClientProps {
  token: string
}

const EXPIRY_OPTIONS: { value: string; label: string; days: number | null }[] = [
  { value: 'never', label: 'No expiration', days: null },
  { value: '30', label: '30 days', days: 30 },
  { value: '90', label: '90 days', days: 90 },
  { value: '365', label: '365 days', days: 365 },
]

const EVENT_LABELS: Record<string, { label: string; description: string }> = {
  'experiment.completed': {
    label: 'Experiment completed',
    description: 'Fired when an experiment run completes successfully.',
  },
  'experiment.failed': {
    label: 'Experiment failed',
    description: 'Fired when an experiment terminates with an error.',
  },
  'simulation.completed': {
    label: 'Simulation completed',
    description: 'Fired when a simulation finishes.',
  },
  'simulation.failed': {
    label: 'Simulation failed',
    description: 'Fired when a simulation fails.',
  },
  'forecast.degraded': {
    label: 'Forecast degraded',
    description: 'Fired when forecast error exceeds configured drift bounds.',
  },
  'schedule.triggered': {
    label: 'Schedule triggered',
    description: 'Fired when a scheduled run starts.',
  },
}

function getTokenStatus(pat: PersonalAccessToken): {
  label: string
  variant: 'success' | 'danger' | 'warning'
} {
  if (pat.revoked_at) {
    return { label: 'Revoked', variant: 'danger' }
  }
  if (pat.expires_at && new Date(pat.expires_at).getTime() <= Date.now()) {
    return { label: 'Expired', variant: 'warning' }
  }
  return { label: 'Active', variant: 'success' }
}

export function IntegrationsClient({ token }: IntegrationsClientProps) {
  const { toast } = useToast()
  const { activeWorkspaceId } = useWorkspaceStore()

  // Data state
  const [tokens, setTokens] = useState<PersonalAccessToken[]>([])
  const [loadingTokens, setLoadingTokens] = useState(true)
  const [tokensError, setTokensError] = useState<string | null>(null)

  const [webhooks, setWebhooks] = useState<WebhookSubscription[]>([])
  const [loadingWebhooks, setLoadingWebhooks] = useState(true)
  const [webhooksError, setWebhooksError] = useState<string | null>(null)

  // PAT creation modal state
  const [createPatOpen, setCreatePatOpen] = useState(false)
  const [patName, setPatName] = useState('')
  const [patScopes, setPatScopes] = useState<PatScope[]>(['read'])
  const [patExpiry, setPatExpiry] = useState<string>('90')
  const [creatingPat, setCreatingPat] = useState(false)
  const [createdPat, setCreatedPat] = useState<PersonalAccessTokenCreated | null>(null)
  const [copiedPat, setCopiedPat] = useState(false)

  // PAT revoke confirmation
  const [patToRevoke, setPatToRevoke] = useState<PersonalAccessToken | null>(null)
  const [revokingPat, setRevokingPat] = useState(false)

  // Webhook creation modal state
  const [createWebhookOpen, setCreateWebhookOpen] = useState(false)
  const [webhookName, setWebhookName] = useState('')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [webhookEvents, setWebhookEvents] = useState<string[]>(['experiment.completed'])
  const [creatingWebhook, setCreatingWebhook] = useState(false)
  const [createdWebhook, setCreatedWebhook] = useState<WebhookSubscriptionCreated | null>(null)
  const [copiedSecret, setCopiedSecret] = useState(false)

  // Webhook row actions
  const [togglingWebhookId, setTogglingWebhookId] = useState<number | null>(null)
  const [testingWebhookId, setTestingWebhookId] = useState<number | null>(null)
  const [webhookToDelete, setWebhookToDelete] = useState<WebhookSubscription | null>(null)
  const [deletingWebhook, setDeletingWebhook] = useState(false)

  // Delivery history inspector
  const [inspectWebhook, setInspectWebhook] = useState<WebhookSubscription | null>(null)
  const [deliveries, setDeliveries] = useState<WebhookDelivery[]>([])
  const [loadingDeliveries, setLoadingDeliveries] = useState(false)
  const [deliveriesError, setDeliveriesError] = useState<string | null>(null)

  const refreshTokens = useCallback(async () => {
    setLoadingTokens(true)
    setTokensError(null)
    try {
      const data = await listPersonalAccessTokens(token)
      startTransition(() => {
        setTokens(data)
        setLoadingTokens(false)
      })
    } catch (error) {
      startTransition(() => {
        setTokensError(
          error instanceof Error ? error.message : 'Failed to load access tokens',
        )
        setLoadingTokens(false)
      })
    }
  }, [token])

  const refreshWebhooks = useCallback(async () => {
    setLoadingWebhooks(true)
    setWebhooksError(null)
    try {
      const data = await listWebhooks(token)
      startTransition(() => {
        setWebhooks(data)
        setLoadingWebhooks(false)
      })
    } catch (error) {
      startTransition(() => {
        setWebhooksError(
          error instanceof Error ? error.message : 'Failed to load webhooks',
        )
        setLoadingWebhooks(false)
      })
    }
  }, [token])

  useEffect(() => {
    if (!token) return
    void refreshTokens()
    void refreshWebhooks()
  }, [token, refreshTokens, refreshWebhooks])

  async function handleCopy(text: string, onDone: (v: boolean) => void) {
    try {
      await navigator.clipboard.writeText(text)
      onDone(true)
      toast('success', 'Copied to clipboard')
      window.setTimeout(() => onDone(false), 2000)
    } catch {
      toast('error', 'Could not copy to clipboard')
    }
  }

  function togglePatScope(scope: PatScope) {
    setPatScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope],
    )
  }

  function resetPatModal() {
    setPatName('')
    setPatScopes(['read'])
    setPatExpiry('90')
    setCreatedPat(null)
    setCopiedPat(false)
  }

  async function handleCreatePat() {
    if (!patName.trim()) {
      toast('error', 'Please enter a token name')
      return
    }
    if (patScopes.length === 0) {
      toast('error', 'Select at least one scope')
      return
    }
    const expiryOption = EXPIRY_OPTIONS.find((opt) => opt.value === patExpiry)
    setCreatingPat(true)
    try {
      const created = await createPersonalAccessToken(token, {
        name: patName.trim(),
        scopes: patScopes,
        expires_in_days: expiryOption?.days ?? null,
      })
      setCreatedPat(created)
      setTokens((prev) => [created, ...prev])
      toast('success', 'Personal access token created')
    } catch (error) {
      toast(
        'error',
        error instanceof Error ? error.message : 'Failed to create access token',
      )
    } finally {
      setCreatingPat(false)
    }
  }

  async function handleConfirmRevokePat() {
    if (!patToRevoke) return
    setRevokingPat(true)
    try {
      await revokePersonalAccessToken(token, patToRevoke.id)
      const nowIso = new Date().toISOString()
      setTokens((prev) =>
        prev.map((item) =>
          item.id === patToRevoke.id ? { ...item, revoked_at: nowIso } : item,
        ),
      )
      setPatToRevoke(null)
      toast('success', 'Token revoked')
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Failed to revoke token')
    } finally {
      setRevokingPat(false)
    }
  }

  function toggleWebhookEvent(eventName: string) {
    setWebhookEvents((prev) =>
      prev.includes(eventName)
        ? prev.filter((e) => e !== eventName)
        : [...prev, eventName],
    )
  }

  function resetWebhookModal() {
    setWebhookName('')
    setWebhookUrl('')
    setWebhookEvents(['experiment.completed'])
    setCreatedWebhook(null)
    setCopiedSecret(false)
  }

  async function handleCreateWebhook() {
    if (!webhookName.trim()) {
      toast('error', 'Please enter a webhook name')
      return
    }
    if (!webhookUrl.trim()) {
      toast('error', 'Please enter a target URL')
      return
    }
    if (webhookEvents.length === 0) {
      toast('error', 'Select at least one event')
      return
    }
    setCreatingWebhook(true)
    try {
      const created = await createWebhook(token, {
        name: webhookName.trim(),
        target_url: webhookUrl.trim(),
        events: webhookEvents,
        workspace_id: activeWorkspaceId ?? null,
      })
      setCreatedWebhook(created)
      setWebhooks((prev) => [created, ...prev])
      toast('success', 'Webhook subscription created')
    } catch (error) {
      toast(
        'error',
        error instanceof Error ? error.message : 'Failed to create webhook',
      )
    } finally {
      setCreatingWebhook(false)
    }
  }

  async function handleToggleWebhook(sub: WebhookSubscription, nextEnabled: boolean) {
    setTogglingWebhookId(sub.id)
    try {
      const updated = await updateWebhook(token, sub.id, { is_enabled: nextEnabled })
      setWebhooks((prev) => prev.map((item) => (item.id === sub.id ? updated : item)))
      toast('success', nextEnabled ? 'Webhook enabled' : 'Webhook paused')
    } catch (error) {
      toast(
        'error',
        error instanceof Error ? error.message : 'Failed to update webhook',
      )
    } finally {
      setTogglingWebhookId(null)
    }
  }

  async function handleSendTestPing(sub: WebhookSubscription) {
    setTestingWebhookId(sub.id)
    try {
      const { delivery } = await testWebhook(token, sub.id)
      if (delivery.delivered) {
        toast('success', `Test delivered (HTTP ${delivery.status_code ?? 200})`)
      } else {
        toast(
          'error',
          delivery.error_message
            ? `Test delivery failed: ${delivery.error_message}`
            : 'Test delivery failed',
        )
      }
      if (inspectWebhook?.id === sub.id) {
        setDeliveries((prev) => [delivery, ...prev])
      }
    } catch (error) {
      toast(
        'error',
        error instanceof Error ? error.message : 'Failed to send test ping',
      )
    } finally {
      setTestingWebhookId(null)
    }
  }

  async function handleConfirmDeleteWebhook() {
    if (!webhookToDelete) return
    setDeletingWebhook(true)
    try {
      await deleteWebhook(token, webhookToDelete.id)
      setWebhooks((prev) => prev.filter((item) => item.id !== webhookToDelete.id))
      if (inspectWebhook?.id === webhookToDelete.id) {
        setInspectWebhook(null)
      }
      setWebhookToDelete(null)
      toast('success', 'Webhook deleted')
    } catch (error) {
      toast(
        'error',
        error instanceof Error ? error.message : 'Failed to delete webhook',
      )
    } finally {
      setDeletingWebhook(false)
    }
  }

  async function handleOpenDeliveries(sub: WebhookSubscription) {
    setInspectWebhook(sub)
    setDeliveries([])
    setDeliveriesError(null)
    setLoadingDeliveries(true)
    try {
      const rows = await listWebhookDeliveries(token, sub.id)
      setDeliveries(rows)
    } catch (error) {
      setDeliveriesError(
        error instanceof Error ? error.message : 'Failed to load delivery history',
      )
    } finally {
      setLoadingDeliveries(false)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <Tabs defaultValue="tokens" className="flex flex-col gap-3">
        <section
          data-slot="page-header-card"
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none"
        >
          <PageHeader
            size="sm"
            title="Integrations"
            description="Manage personal access tokens for API clients and signed outbound webhooks."
          />
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <TabsList aria-label="Integration sections">
              <TabsTrigger value="tokens" icon={Shield}>
                Personal Access Tokens
              </TabsTrigger>
              <TabsTrigger value="webhooks" icon={Globe}>
                Outbound Webhooks
              </TabsTrigger>
            </TabsList>
          </div>
        </section>

        {/* ── Personal Access Tokens ─────────────────────────────────────── */}
        <TabsContent value="tokens" className="mt-0">
          <Card as="section" aria-label="Personal Access Tokens">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    resetPatModal()
                    setCreatePatOpen(true)
                  }}
                >
                  <Plus aria-hidden="true" />
                  New token
                </Button>
              }
            >
              <CardTitle>Personal Access Tokens</CardTitle>
              <CardDescription>
                Authenticate scripts, CI pipelines, and CLI clients using{' '}
                <Text as="span" mono size="xs">
                  Authorization: Bearer ezc_pat_…
                </Text>
              </CardDescription>
            </CardHeader>

            <CardContent className="flex flex-col gap-4">
              {loadingTokens && <Spinner label="Loading tokens…" />}
              {tokensError && <Alert variant="danger" description={tokensError} />}
              {!loadingTokens && !tokensError && tokens.length === 0 && (
                <EmptyState
                  variant="plain"
                  size="compact"
                  icon={<Shield className="size-5 text-(--text-muted)" aria-hidden="true" />}
                  title="No personal access tokens"
                  description="Create a token to access the DigiRES API from automated workflows."
                />
              )}
              {!loadingTokens && !tokensError && tokens.length > 0 && (
                <Table scrollable={false}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Name</TableHead>
                      <TableHead>Prefix</TableHead>
                      <TableHead>Scopes</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Last used</TableHead>
                      <TableHead>Expires</TableHead>
                      <TableHead numeric>Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {tokens.map((pat) => {
                      const status = getTokenStatus(pat)
                      return (
                        <TableRow key={pat.id}>
                          <TableCell>
                            <Text size="xs" weight="medium">
                              {pat.name}
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Text as="span" mono size="xs" tone="soft">
                              {pat.token_prefix}…
                            </Text>
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-wrap gap-1">
                              {pat.scopes.map((scope) => (
                                <Badge key={scope} variant="neutral" size="xs" mono>
                                  {scope}
                                </Badge>
                              ))}
                            </div>
                          </TableCell>
                          <TableCell>
                            <Badge variant={status.variant} size="xs" dot>
                              {status.label}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <Text as="span" size="xs" tone="muted">
                              {pat.last_used_at ? formatDate(pat.last_used_at) : 'Never'}
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Text as="span" size="xs" tone="muted">
                              {pat.expires_at ? formatDate(pat.expires_at) : 'Never'}
                            </Text>
                          </TableCell>
                          <TableCell numeric>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={Boolean(pat.revoked_at)}
                              className="text-(--danger-foreground) hover:text-(--danger-foreground)"
                              onClick={() => setPatToRevoke(pat)}
                            >
                              <Trash2 className="size-3.5" aria-hidden="true" />
                              Revoke
                            </Button>
                          </TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── Outbound Webhooks ──────────────────────────────────────────── */}
        <TabsContent value="webhooks" className="mt-0">
          <Card as="section" aria-label="Outbound Webhooks">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    resetWebhookModal()
                    setCreateWebhookOpen(true)
                  }}
                >
                  <Plus aria-hidden="true" />
                  New webhook
                </Button>
              }
            >
              <CardTitle>Outbound Webhooks</CardTitle>
              <CardDescription>
                Deliver HMAC-SHA256 signed JSON event payloads to external HTTPS endpoints.
              </CardDescription>
            </CardHeader>

            <CardContent className="flex flex-col gap-4">
              {loadingWebhooks && <Spinner label="Loading webhooks…" />}
              {webhooksError && <Alert variant="danger" description={webhooksError} />}
              {!loadingWebhooks && !webhooksError && webhooks.length === 0 && (
                <EmptyState
                  variant="plain"
                  size="compact"
                  icon={<Globe className="size-5 text-(--text-muted)" aria-hidden="true" />}
                  title="No outbound webhooks"
                  description="Subscribe an endpoint to receive signed notifications for experiment, simulation, and forecast events."
                />
              )}
              {!loadingWebhooks && !webhooksError && webhooks.length > 0 && (
                <div className="divide-y divide-(--border-subtle)">
                  {webhooks.map((sub) => (
                    <div
                      key={sub.id}
                      className="flex flex-col gap-3 py-4 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:justify-between"
                    >
                      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <Text size="sm" weight="semibold">
                            {sub.name}
                          </Text>
                          <Badge
                            variant={sub.is_enabled ? 'success' : 'neutral'}
                            size="xs"
                            dot
                          >
                            {sub.is_enabled ? 'Enabled' : 'Paused'}
                          </Badge>
                          <Text as="span" mono size="xs" tone="muted">
                            Secret {sub.signing_secret_preview}
                          </Text>
                        </div>
                        <Text size="xs" tone="soft" mono truncate>
                          {sub.target_url}
                        </Text>
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {sub.events.map((ev) => (
                            <Badge key={ev} variant="outline" size="xs" mono>
                              {ev}
                            </Badge>
                          ))}
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        <Switch
                          checked={sub.is_enabled}
                          loading={togglingWebhookId === sub.id}
                          ariaLabel={`Toggle ${sub.name}`}
                          onCheckedChange={(checked) =>
                            void handleToggleWebhook(sub, checked)
                          }
                        />
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={testingWebhookId === sub.id}
                          onClick={() => void handleSendTestPing(sub)}
                        >
                          <Play className="size-3.5" aria-hidden="true" />
                          {testingWebhookId === sub.id ? 'Sending…' : 'Send test'}
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => void handleOpenDeliveries(sub)}
                        >
                          <History className="size-3.5" aria-hidden="true" />
                          Deliveries
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-sm"
                          aria-label={`Delete ${sub.name}`}
                          className="hover:text-(--danger-foreground)"
                          onClick={() => setWebhookToDelete(sub)}
                        >
                          <Trash2 className="size-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* ── Create PAT Dialog ────────────────────────────────────────────── */}
      <Dialog
        open={createPatOpen}
        onOpenChange={(open) => {
          setCreatePatOpen(open)
          if (!open) resetPatModal()
        }}
      >
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>
              {createdPat ? 'Copy your new access token' : 'Create personal access token'}
            </DialogTitle>
            <DialogDescription>
              {createdPat
                ? 'Store this token securely. For your security, it will never be shown again.'
                : 'Generate a scoped Bearer token for scripts, notebooks, or CI jobs.'}
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-4">
            {createdPat ? (
              <>
                <Alert
                  variant="warning"
                  title="Shown once"
                  description="Copy this token now. Once you close this dialog, only its prefix will remain visible."
                />
                <div className="flex items-end gap-2">
                  <div className="min-w-0 flex-1">
                    <Input
                      id="created-pat-value"
                      label="Personal access token"
                      value={createdPat.token}
                      readOnly
                      className="font-mono text-xs"
                    />
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void handleCopy(createdPat.token, setCopiedPat)}
                  >
                    {copiedPat ? (
                      <Check className="size-4" aria-hidden="true" />
                    ) : (
                      <Copy className="size-4" aria-hidden="true" />
                    )}
                    {copiedPat ? 'Copied' : 'Copy'}
                  </Button>
                </div>
              </>
            ) : (
              <>
                <Input
                  id="pat-name"
                  label="Token name"
                  placeholder="e.g. GitHub Actions CI"
                  maxLength={120}
                  value={patName}
                  onChange={(event) => setPatName(event.target.value)}
                />

                <Field>
                  <FieldLabel>Scopes</FieldLabel>
                  <FieldDescription>
                    Choose the permissions granted to clients using this token.
                  </FieldDescription>
                  <div className="flex flex-col gap-2 pt-1">
                    {PAT_SCOPES.map((scope) => (
                      <label
                        key={scope}
                        className="flex cursor-pointer items-center gap-2.5 text-sm text-(--text-default)"
                      >
                        <Checkbox
                          checked={patScopes.includes(scope)}
                          onCheckedChange={() => togglePatScope(scope)}
                        />
                        <Text as="span" mono size="xs" weight="medium">
                          {scope}
                        </Text>
                        <Text as="span" size="xs" tone="muted">
                          {scope === 'read'
                            ? 'Read environments, experiments, and results'
                            : 'Trigger runs and mutate resources'}
                        </Text>
                      </label>
                    ))}
                  </div>
                </Field>

                <Field>
                  <FieldLabel htmlFor="pat-expiry">Expiration</FieldLabel>
                  <Select value={patExpiry} onValueChange={setPatExpiry}>
                    <SelectTrigger id="pat-expiry">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {EXPIRY_OPTIONS.map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {option.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
              </>
            )}
          </DialogBody>

          <DialogFooter>
            {createdPat ? (
              <Button type="button" onClick={() => setCreatePatOpen(false)}>
                Done
              </Button>
            ) : (
              <>
                <Button
                  type="button"
                  variant="outline"
                  disabled={creatingPat}
                  onClick={() => setCreatePatOpen(false)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  disabled={creatingPat}
                  onClick={() => void handleCreatePat()}
                >
                  {creatingPat ? 'Creating…' : 'Create token'}
                </Button>
              </>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Create Webhook Dialog ────────────────────────────────────────── */}
      <Dialog
        open={createWebhookOpen}
        onOpenChange={(open) => {
          setCreateWebhookOpen(open)
          if (!open) resetWebhookModal()
        }}
      >
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>
              {createdWebhook
                ? 'Save your webhook signing secret'
                : 'Create outbound webhook'}
            </DialogTitle>
            <DialogDescription>
              {createdWebhook
                ? 'Verify incoming requests by computing HMAC-SHA256 over "<timestamp>.<raw_body>" and comparing with X-DigiRES-Signature.'
                : 'Register a public HTTPS endpoint and subscribe to lifecycle events.'}
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-4">
            {createdWebhook ? (
              <>
                <Alert
                  variant="warning"
                  title="Shown once"
                  description="Copy this HMAC signing secret now. It will be masked in future responses."
                />
                <div className="flex items-end gap-2">
                  <div className="min-w-0 flex-1">
                    <Input
                      id="created-webhook-secret"
                      label="Signing secret"
                      value={createdWebhook.signing_secret}
                      readOnly
                      className="font-mono text-xs"
                    />
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() =>
                      void handleCopy(createdWebhook.signing_secret, setCopiedSecret)
                    }
                  >
                    {copiedSecret ? (
                      <Check className="size-4" aria-hidden="true" />
                    ) : (
                      <Copy className="size-4" aria-hidden="true" />
                    )}
                    {copiedSecret ? 'Copied' : 'Copy'}
                  </Button>
                </div>
              </>
            ) : (
              <>
                <Input
                  id="webhook-name"
                  label="Name"
                  placeholder="e.g. Ops Slack Relay"
                  maxLength={120}
                  value={webhookName}
                  onChange={(event) => setWebhookName(event.target.value)}
                />

                <Input
                  id="webhook-url"
                  label="Target URL"
                  type="url"
                  placeholder="https://hooks.example.com/digires"
                  maxLength={500}
                  hint="Must be a public HTTPS (or HTTP) URL. Private networks and cloud metadata hosts are blocked."
                  value={webhookUrl}
                  onChange={(event) => setWebhookUrl(event.target.value)}
                />

                <Field>
                  <FieldLabel>Subscribed events</FieldLabel>
                  <div className="flex flex-col gap-1.5 pt-1">
                    {WEBHOOK_EVENTS.map((eventName) => {
                      const meta = EVENT_LABELS[eventName]
                      const checked = webhookEvents.includes(eventName)
                      return (
                        <label
                          key={eventName}
                          className={`flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 text-sm transition-colors duration-150 ${
                            checked
                              ? 'border-(--interactive-selected-border) bg-(--interactive-selected-bg)'
                              : 'border-(--border-subtle) bg-(--surface-bg) hover:bg-(--surface-hover)'
                          }`}
                        >
                          <Checkbox
                            className="mt-0.5 shrink-0"
                            checked={checked}
                            onCheckedChange={() => toggleWebhookEvent(eventName)}
                          />
                          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <Text as="span" size="xs" weight="semibold">
                                {meta?.label ?? eventName}
                              </Text>
                              <Text as="span" mono size="2xs" tone="muted">
                                {eventName}
                              </Text>
                            </div>
                            {meta && (
                              <Text as="span" size="xs" tone="muted">
                                {meta.description}
                              </Text>
                            )}
                          </div>
                        </label>
                      )
                    })}
                  </div>
                </Field>
              </>
            )}
          </DialogBody>

          <DialogFooter>
            {createdWebhook ? (
              <Button type="button" onClick={() => setCreateWebhookOpen(false)}>
                Done
              </Button>
            ) : (
              <>
                <Button
                  type="button"
                  variant="outline"
                  disabled={creatingWebhook}
                  onClick={() => setCreateWebhookOpen(false)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  disabled={creatingWebhook}
                  onClick={() => void handleCreateWebhook()}
                >
                  {creatingWebhook ? 'Creating…' : 'Create webhook'}
                </Button>
              </>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Delivery History Dialog ──────────────────────────────────────── */}
      <Dialog
        open={inspectWebhook !== null}
        onOpenChange={(open) => {
          if (!open) setInspectWebhook(null)
        }}
      >
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>
              Delivery history{inspectWebhook ? ` — ${inspectWebhook.name}` : ''}
            </DialogTitle>
            <DialogDescription>
              Recent signed HTTP delivery attempts and responses for this subscription.
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-4">
            {loadingDeliveries && <Spinner label="Loading deliveries…" />}
            {deliveriesError && <Alert variant="danger" description={deliveriesError} />}
            {!loadingDeliveries && !deliveriesError && deliveries.length === 0 && (
              <EmptyState
                variant="plain"
                size="compact"
                icon={<History className="size-5 text-(--text-muted)" aria-hidden="true" />}
                title="No deliveries yet"
                description="Send a test ping or wait for a subscribed event to fire."
              />
            )}
            {!loadingDeliveries && !deliveriesError && deliveries.length > 0 && (
              <Table scrollable={false}>
                <TableHeader>
                  <TableRow>
                    <TableHead>Status</TableHead>
                    <TableHead>Event</TableHead>
                    <TableHead>Timestamp</TableHead>
                    <TableHead>Error</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {deliveries.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell>
                        <Badge
                          variant={row.delivered ? 'success' : 'danger'}
                          size="xs"
                          dot
                          mono
                        >
                          {row.status_code != null
                            ? `HTTP ${row.status_code}`
                            : 'Failed'}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Text as="span" mono size="xs">
                          {row.event_type}
                        </Text>
                      </TableCell>
                      <TableCell>
                        <Text as="span" mono size="xs" tone="muted">
                          {formatDate(row.created_at)}
                        </Text>
                      </TableCell>
                      <TableCell wrap>
                        <Text as="span" size="xs" tone={row.error_message ? 'danger' : 'muted'}>
                          {row.error_message ?? '—'}
                        </Text>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </DialogBody>

          <DialogFooter>
            {inspectWebhook && (
              <Button
                type="button"
                variant="outline"
                disabled={testingWebhookId === inspectWebhook.id}
                onClick={() => void handleSendTestPing(inspectWebhook)}
              >
                <Play className="size-3.5" aria-hidden="true" />
                Send test ping
              </Button>
            )}
            <Button type="button" onClick={() => setInspectWebhook(null)}>
              Close
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Revoke PAT Confirm Dialog ────────────────────────────────────── */}
      <ConfirmDialog
        open={patToRevoke !== null}
        onOpenChange={(open) => {
          if (!open) setPatToRevoke(null)
        }}
        title="Revoke personal access token?"
        itemKind="Personal access token"
        itemName={patToRevoke ? `${patToRevoke.name} (${patToRevoke.token_prefix}…)` : undefined}
        consequence="Any machine client or script using this token will immediately receive 401 Unauthorized."
        confirmLabel="Revoke token"
        confirmLoading={revokingPat}
        onConfirm={() => void handleConfirmRevokePat()}
      />

      {/* ── Delete Webhook Confirm Dialog ────────────────────────────────── */}
      <ConfirmDialog
        open={webhookToDelete !== null}
        onOpenChange={(open) => {
          if (!open) setWebhookToDelete(null)
        }}
        title="Delete webhook subscription?"
        itemKind="Outbound webhook"
        itemName={webhookToDelete?.name}
        consequence="Event deliveries to this endpoint and its delivery history will be permanently removed."
        confirmLabel="Delete webhook"
        confirmLoading={deletingWebhook}
        onConfirm={() => void handleConfirmDeleteWebhook()}
      />
    </div>
  )
}
