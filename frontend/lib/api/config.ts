import { apiFetch } from '@/lib/api/core'

export interface ConfigParameterRead {
  id: number
  scope: string
  scope_id: number | null
  key: string
  value_json: unknown
  description: string | null
  updated_by: number | null
  updated_at: string
}

export function getConfigParams(
  token: string,
  scope: string,
  scopeId?: number,
): Promise<ConfigParameterRead[]> {
  const qs = new URLSearchParams()
  qs.set('scope', scope)
  if (scopeId !== undefined) qs.set('scope_id', String(scopeId))
  return apiFetch<ConfigParameterRead[]>(`/config?${qs.toString()}`, {
    token,
    cache: 'no-store',
  })
}

export function updateConfigParam(
  token: string,
  key: string,
  value: unknown,
  scope: string,
  scopeId?: number,
): Promise<ConfigParameterRead> {
  const encodedKey = key.split('/').map(encodeURIComponent).join('/')
  return apiFetch<ConfigParameterRead>(`/config/${encodedKey}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify({
      value_json: value,
      scope,
      scope_id: scopeId ?? null,
    }),
  })
}

/** Removes an override, so the value of the scope above it applies again. */
export function deleteConfigParam(token: string, key: string, scope: string, scopeId?: number): Promise<null> {
  const encodedKey = key.split('/').map(encodeURIComponent).join('/')
  const qs = new URLSearchParams({ scope })
  if (scopeId !== undefined) qs.set('scope_id', String(scopeId))
  return apiFetch<null>(`/config/${encodedKey}?${qs.toString()}`, { method: 'DELETE', token })
}
