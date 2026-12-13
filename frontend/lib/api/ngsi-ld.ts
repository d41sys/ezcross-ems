import { apiFetch } from '@/lib/api/core'

export interface NgsiLdValidationIssue {
  code: string
  path: string
  message: string
}

export interface NgsiLdValidationResponse {
  valid: boolean
  errors: NgsiLdValidationIssue[]
  warnings: NgsiLdValidationIssue[]
  entity_count: number
  entity_types: Record<string, number>
}

export interface NgsiLdBundle {
  '@context': string | Array<string | Record<string, unknown>>
  entities: Array<Record<string, unknown>>
}

export interface NgsiLdExportResponse {
  environment_id: number
  environment_name: string
  entity_count: number
  entity_types: Record<string, number>
  bundle: NgsiLdBundle
}

export interface NgsiLdImportRequest {
  bundle: Record<string, unknown>
  workspaceId?: number
  nameOverride?: string
}

export interface NgsiLdImportResponse {
  environment_id: number
  name: string
  country: string
  buildings_created: number
  assets_created: number
  warnings: string[]
}

export interface NgsiLdPushRequest {
  brokerUrl?: string
  tenant?: string
}

export interface NgsiLdPushResponse {
  environment_id: number
  broker_url: string
  tenant: string | null
  status_code: number
  upserted_count: number
  entity_ids: string[]
  errors: Array<Record<string, unknown>>
}

export interface NgsiLdTemporalQueryRequest {
  brokerUrl?: string
  entityId: string
  attribute: string
  startDate: string
  endDate: string
  tenant?: string
}

export interface NgsiLdTemporalPoint {
  timestamp: string
  value: number
}

export interface NgsiLdTemporalQueryResponse {
  broker_url: string
  entity_id: string
  attribute: string
  tenant: string | null
  point_count: number
  start: string | null
  end: string | null
  points: NgsiLdTemporalPoint[]
}

export function exportEnvironmentToNgsiLd(
  environmentId: number,
  token?: string,
): Promise<NgsiLdExportResponse> {
  return apiFetch<NgsiLdExportResponse>(
    `/ngsi-ld/environments/${environmentId}/export`,
    { token, cache: 'no-store' },
  )
}

export function validateNgsiLdBundle(
  bundle: Record<string, unknown>,
  token?: string,
): Promise<NgsiLdValidationResponse> {
  return apiFetch<NgsiLdValidationResponse>('/ngsi-ld/validate', {
    method: 'POST',
    body: JSON.stringify({ bundle }),
    token,
  })
}

export function importNgsiLdEnvironment(
  req: NgsiLdImportRequest,
  token?: string,
): Promise<NgsiLdImportResponse> {
  return apiFetch<NgsiLdImportResponse>('/ngsi-ld/import', {
    method: 'POST',
    body: JSON.stringify({
      bundle: req.bundle,
      ...(req.workspaceId !== undefined ? { workspace_id: req.workspaceId } : {}),
      ...(req.nameOverride !== undefined ? { name_override: req.nameOverride } : {}),
    }),
    token,
  })
}

export function pushEnvironmentToNgsiLdBroker(
  environmentId: number,
  req: NgsiLdPushRequest = {},
  token?: string,
): Promise<NgsiLdPushResponse> {
  return apiFetch<NgsiLdPushResponse>(
    `/ngsi-ld/environments/${environmentId}/push`,
    {
      method: 'POST',
      body: JSON.stringify({
        ...(req.brokerUrl ? { broker_url: req.brokerUrl } : {}),
        ...(req.tenant ? { tenant: req.tenant } : {}),
      }),
      token,
    },
  )
}

export function queryNgsiLdTemporal(
  req: NgsiLdTemporalQueryRequest,
  token?: string,
): Promise<NgsiLdTemporalQueryResponse> {
  return apiFetch<NgsiLdTemporalQueryResponse>('/ngsi-ld/temporal/query', {
    method: 'POST',
    body: JSON.stringify({
      ...(req.brokerUrl ? { broker_url: req.brokerUrl } : {}),
      entity_id: req.entityId,
      attribute: req.attribute,
      start_date: req.startDate,
      end_date: req.endDate,
      ...(req.tenant ? { tenant: req.tenant } : {}),
    }),
    token,
  })
}
