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

// ─── Library API — Datasets ──────────────────────────────────────────────────

export function getLibraryDatasets(
  token: string,
  workspaceId: number,
  params?: { search?: string; category?: string; tags?: string[] },
): Promise<DatasetRead[]> {
  const qs = new URLSearchParams()
  if (params?.search) qs.set('search', params.search)
  if (params?.category) qs.set('category', params.category)
  if (params?.tags?.length) qs.set('tags', params.tags.join(','))
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<DatasetRead[]>(`/library/datasets${query}`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}

export function uploadLibraryDataset(
  token: string,
  workspaceId: number,
  formData: FormData,
): Promise<DatasetRead> {
  return apiFetch<DatasetRead>('/library/datasets', {
    method: 'POST',
    token,
    workspaceId,
    body: formData,
  })
}

export function getLibraryDataset(
  token: string,
  workspaceId: number,
  id: number,
): Promise<DatasetReadWithPreview> {
  return apiFetch<DatasetReadWithPreview>(`/library/datasets/${id}`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}

export function deleteLibraryDataset(
  token: string,
  workspaceId: number,
  id: number,
): Promise<null> {
  return apiFetch<null>(`/library/datasets/${id}`, {
    method: 'DELETE',
    token,
    workspaceId,
  })
}

// ─── Library API — References ────────────────────────────────────────────────

export function getLibraryReferences(
  token: string,
  workspaceId: number,
  params?: { search?: string; ref_type?: string },
): Promise<ReferenceRead[]> {
  const qs = new URLSearchParams()
  if (params?.search) qs.set('search', params.search)
  if (params?.ref_type) qs.set('ref_type', params.ref_type)
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<ReferenceRead[]>(`/library/references${query}`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}

export function createLibraryReference(
  token: string,
  workspaceId: number,
  formData: FormData,
): Promise<ReferenceRead> {
  return apiFetch<ReferenceRead>('/library/references', {
    method: 'POST',
    token,
    workspaceId,
    body: formData,
  })
}

export function updateLibraryReference(
  token: string,
  workspaceId: number,
  id: number,
  data: Partial<ReferenceRead>,
): Promise<ReferenceRead> {
  return apiFetch<ReferenceRead>(`/library/references/${id}`, {
    method: 'PATCH',
    token,
    workspaceId,
    body: JSON.stringify(data),
  })
}

export function deleteLibraryReference(
  token: string,
  workspaceId: number,
  id: number,
): Promise<null> {
  return apiFetch<null>(`/library/references/${id}`, {
    method: 'DELETE',
    token,
    workspaceId,
  })
}

// ─── Library API — Simulations ───────────────────────────────────────────────

export function getLibrarySimulations(
  token: string,
  workspaceId: number,
  params?: { search?: string; algorithm?: string },
): Promise<SimulationRunLibraryRead[]> {
  const qs = new URLSearchParams()
  if (params?.search) qs.set('search', params.search)
  if (params?.algorithm) qs.set('algorithm', params.algorithm)
  const query = qs.toString() ? `?${qs.toString()}` : ''
  return apiFetch<SimulationRunLibraryRead[]>(`/library/simulations${query}`, {
    token,
    workspaceId,
    cache: 'no-store',
  })
}
