import { apiFetch } from '@/lib/api/core'

export type PatScope = 'read' | 'write'

export const PAT_SCOPES: readonly PatScope[] = ['read', 'write'] as const

export const WEBHOOK_EVENTS = [
  'experiment.completed',
  'experiment.failed',
  'simulation.completed',
  'simulation.failed',
  'forecast.degraded',
  'schedule.triggered',
] as const

export type WebhookEventType = (typeof WEBHOOK_EVENTS)[number]

export interface PersonalAccessToken {
  id: number
  name: string
  token_prefix: string
  scopes: string[]
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  created_at: string
}

export interface PersonalAccessTokenCreated extends PersonalAccessToken {
  token: string
}

export interface PatCreateInput {
  name: string
  scopes: PatScope[]
  expires_in_days?: number | null
}

export interface WebhookSubscription {
  id: number
  workspace_id: number | null
  name: string
  target_url: string
  signing_secret_preview: string
  events: string[]
  is_enabled: boolean
  created_at: string
  updated_at: string
}

export interface WebhookSubscriptionCreated extends WebhookSubscription {
  signing_secret: string
}

export interface WebhookCreateInput {
  name: string
  target_url: string
  events: string[]
  workspace_id?: number | null
  is_enabled?: boolean
}

export interface WebhookUpdateInput {
  name?: string
  target_url?: string
  events?: string[]
  is_enabled?: boolean
}

export interface WebhookDelivery {
  id: number
  subscription_id: number
  event_type: string
  payload_json: Record<string, unknown>
  status_code: number | null
  delivered: boolean
  error_message: string | null
  attempt_count: number
  created_at: string
}

export interface WebhookTestResponse {
  delivery: WebhookDelivery
}

function encodePositiveIntId(value: number, name: string): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive integer`)
  }
  return encodeURIComponent(String(value))
}

export function listPersonalAccessTokens(token: string): Promise<PersonalAccessToken[]> {
  return apiFetch<PersonalAccessToken[]>('/integrations/tokens', {
    token,
    cache: 'no-store',
  })
}

export function createPersonalAccessToken(
  token: string,
  input: PatCreateInput,
): Promise<PersonalAccessTokenCreated> {
  return apiFetch<PersonalAccessTokenCreated>('/integrations/tokens', {
    method: 'POST',
    token,
    body: JSON.stringify(input),
  })
}

export async function revokePersonalAccessToken(
  token: string,
  tokenId: number,
): Promise<void> {
  const encodedId = encodePositiveIntId(tokenId, 'tokenId')
  await apiFetch<null>(`/integrations/tokens/${encodedId}`, {
    method: 'DELETE',
    token,
  })
}

export function listWebhooks(
  token: string,
  workspaceId?: number | null,
): Promise<WebhookSubscription[]> {
  const params = new URLSearchParams()
  if (
    typeof workspaceId === 'number' &&
    Number.isSafeInteger(workspaceId) &&
    workspaceId > 0
  ) {
    params.set('workspace_id', String(workspaceId))
  }
  const query = params.toString()
  const path = query ? `/integrations/webhooks?${query}` : '/integrations/webhooks'
  return apiFetch<WebhookSubscription[]>(path, {
    token,
    cache: 'no-store',
  })
}

export function createWebhook(
  token: string,
  input: WebhookCreateInput,
): Promise<WebhookSubscriptionCreated> {
  return apiFetch<WebhookSubscriptionCreated>('/integrations/webhooks', {
    method: 'POST',
    token,
    body: JSON.stringify(input),
  })
}

export async function updateWebhook(
  token: string,
  webhookId: number,
  input: WebhookUpdateInput,
): Promise<WebhookSubscription> {
  const encodedId = encodePositiveIntId(webhookId, 'webhookId')
  return apiFetch<WebhookSubscription>(`/integrations/webhooks/${encodedId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(input),
  })
}

export async function deleteWebhook(token: string, webhookId: number): Promise<void> {
  const encodedId = encodePositiveIntId(webhookId, 'webhookId')
  await apiFetch<null>(`/integrations/webhooks/${encodedId}`, {
    method: 'DELETE',
    token,
  })
}

export async function testWebhook(
  token: string,
  webhookId: number,
): Promise<WebhookTestResponse> {
  const encodedId = encodePositiveIntId(webhookId, 'webhookId')
  return apiFetch<WebhookTestResponse>(`/integrations/webhooks/${encodedId}/test`, {
    method: 'POST',
    token,
  })
}

export async function listWebhookDeliveries(
  token: string,
  webhookId: number,
  limit = 50,
): Promise<WebhookDelivery[]> {
  const encodedId = encodePositiveIntId(webhookId, 'webhookId')
  const clamped = Math.min(100, Math.max(1, Math.trunc(Number.isFinite(limit) ? limit : 50)))
  return apiFetch<WebhookDelivery[]>(
    `/integrations/webhooks/${encodedId}/deliveries?limit=${clamped}`,
    {
      token,
      cache: 'no-store',
    },
  )
}
