import { apiFetch } from '@/lib/api/core'

export type DatasetCategory = 'DEMAND' | 'PV' | 'WEATHER' | 'TARIFF' | 'OTHER'
export type DatasetFileType = 'CSV' | 'EXCEL' | 'JSON'

export interface DatasetRead {
  id: number
  workspace_id: number
  name: string
  file_type: DatasetFileType
  category: DatasetCategory
  file_path: string
  file_size_bytes: number | null
  row_count: number | null
  tags: string[]
  metadata_: Record<string, unknown> | null
  uploaded_by: number
  created_at: string
}

export interface DatasetReadWithPreview extends DatasetRead {
  preview_columns: string[]
  preview_rows: unknown[][]
}

export type ReferenceType = 'PAPER' | 'REPORT' | 'LINK' | 'NOTE'

export interface ReferenceRead {
  id: number
  workspace_id: number
  name: string
  ref_type: ReferenceType
  url: string | null
  file_path: string | null
  authors: string | null
  year: number | null
  doi: string | null
  tags: string[]
  description: string | null
  uploaded_by: number
  created_at: string
}

export interface SimulationRunLibraryRead {
  id: number
  workspace_id: number
  environment_id: number
  environment_name: string
  algorithm: string
  status: string
  created_at: string
  completed_at: string | null
}

// ─── Library API — Validation Helpers ────────────────────────────────────────

function assertPositiveIntId(value: number, name: string): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive integer`)
  }
  return value
}

function encodeIdSegment(value: number, name: string): string {
  return encodeURIComponent(String(assertPositiveIntId(value, name)))
}

function normalizeQueryString(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const trimmed = value.trim()
  return trimmed.length > 0 ? trimmed : undefined
}

// ─── Library API — Datasets ──────────────────────────────────────────────────

export async function getLibraryDatasets(
  token: string,
  workspaceId: number,
  params?: { search?: string; category?: string; tags?: string[] },
): Promise<DatasetRead[]> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const qs = new URLSearchParams()
  const search = normalizeQueryString(params?.search)
  const category = normalizeQueryString(params?.category)
  const tags = Array.isArray(params?.tags)
    ? params.tags
        .map((tag) => normalizeQueryString(tag))
        .filter((tag): tag is string => tag !== undefined)
    : []
  if (search) qs.set('search', search)
  if (category) qs.set('category', category)
  if (tags.length > 0) qs.set('tags', tags.join(','))
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<DatasetRead[]>(`/library/datasets${query}`, {
    token,
    workspaceId: validWorkspaceId,
    cache: 'no-store',
  })
}

export async function uploadLibraryDataset(
  token: string,
  workspaceId: number,
  formData: FormData,
): Promise<DatasetRead> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  return apiFetch<DatasetRead>('/library/datasets', {
    method: 'POST',
    token,
    workspaceId: validWorkspaceId,
    body: formData,
  })
}

export async function getLibraryDataset(
  token: string,
  workspaceId: number,
  id: number,
): Promise<DatasetReadWithPreview> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const encodedId = encodeIdSegment(id, 'datasetId')
  return apiFetch<DatasetReadWithPreview>(`/library/datasets/${encodedId}`, {
    token,
    workspaceId: validWorkspaceId,
    cache: 'no-store',
  })
}

export async function deleteLibraryDataset(
  token: string,
  workspaceId: number,
  id: number,
): Promise<null> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const encodedId = encodeIdSegment(id, 'datasetId')
  return apiFetch<null>(`/library/datasets/${encodedId}`, {
    method: 'DELETE',
    token,
    workspaceId: validWorkspaceId,
  })
}

// ─── Library API — References ────────────────────────────────────────────────

export async function getLibraryReferences(
  token: string,
  workspaceId: number,
  params?: { search?: string; ref_type?: string },
): Promise<ReferenceRead[]> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const qs = new URLSearchParams()
  const search = normalizeQueryString(params?.search)
  const refType = normalizeQueryString(params?.ref_type)
  if (search) qs.set('search', search)
  if (refType) qs.set('ref_type', refType)
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<ReferenceRead[]>(`/library/references${query}`, {
    token,
    workspaceId: validWorkspaceId,
    cache: 'no-store',
  })
}

export async function createLibraryReference(
  token: string,
  workspaceId: number,
  formData: FormData,
): Promise<ReferenceRead> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  return apiFetch<ReferenceRead>('/library/references', {
    method: 'POST',
    token,
    workspaceId: validWorkspaceId,
    body: formData,
  })
}

export async function updateLibraryReference(
  token: string,
  workspaceId: number,
  id: number,
  data: Partial<ReferenceRead>,
): Promise<ReferenceRead> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const encodedId = encodeIdSegment(id, 'referenceId')
  return apiFetch<ReferenceRead>(`/library/references/${encodedId}`, {
    method: 'PATCH',
    token,
    workspaceId: validWorkspaceId,
    body: JSON.stringify(data),
  })
}

export async function deleteLibraryReference(
  token: string,
  workspaceId: number,
  id: number,
): Promise<null> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const encodedId = encodeIdSegment(id, 'referenceId')
  return apiFetch<null>(`/library/references/${encodedId}`, {
    method: 'DELETE',
    token,
    workspaceId: validWorkspaceId,
  })
}

// ─── Library API — Simulations ───────────────────────────────────────────────

export async function getLibrarySimulations(
  token: string,
  workspaceId: number,
  params?: { search?: string; algorithm?: string },
): Promise<SimulationRunLibraryRead[]> {
  const validWorkspaceId = assertPositiveIntId(workspaceId, 'workspaceId')
  const qs = new URLSearchParams()
  const search = normalizeQueryString(params?.search)
  const algorithm = normalizeQueryString(params?.algorithm)
  if (search) qs.set('search', search)
  if (algorithm) qs.set('algorithm', algorithm)
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<SimulationRunLibraryRead[]>(`/library/simulations${query}`, {
    token,
    workspaceId: validWorkspaceId,
    cache: 'no-store',
  })
}
