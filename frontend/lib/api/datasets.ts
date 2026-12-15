import { apiFetch, apiFetchBlob } from '@/lib/api/core'

export type DatasetCategory = 'DEMAND' | 'PV' | 'WEATHER' | 'TARIFF' | 'OTHER'
export type FileType = 'CSV' | 'EXCEL' | 'JSON'
export type DataQualityGrade = 'excellent' | 'good' | 'fair' | 'poor'
export type DataQualitySeverity = 'info' | 'warning' | 'critical'

export interface DataQualityIssue {
  code: string
  severity: DataQualitySeverity
  count: number
  message: string
  column?: string | null
}

export interface ColumnQuality {
  column: string
  total_points: number
  missing_count: number
  missing_pct: number
  gap_count: number
  spike_count: number
  stuck_run_count: number
  stuck_points: number
  out_of_bounds_count: number
  quality_score: number
  grade: DataQualityGrade
  issues: DataQualityIssue[]
}

export interface DatasetQualityCheckInput {
  values?: (number | null)[]
  timestamps?: string[]
  expected_interval_minutes?: number
  min_bound?: number
  max_bound?: number
  stuck_run_threshold?: number
  spike_z_threshold?: number
  notify?: boolean
}

export interface DatasetQualityReport {
  dataset_id: number
  dataset_name: string
  checked_at: string
  overall_score: number
  grade: DataQualityGrade
  total_rows: number
  columns_checked: number
  missing_pct: number
  gap_count: number
  spike_count: number
  stuck_run_count: number
  stuck_points: number
  out_of_bounds_count: number
  columns: ColumnQuality[]
  issues: DataQualityIssue[]
  notifications_created: number
}

export interface Dataset {
  id: number
  name: string
  description: string | null
  file_type: FileType
  category: DatasetCategory
  file_size_bytes: number
  row_count: number | null
  metadata_: {
    columns?: string[]
    first_date?: string
    last_date?: string
    resolution_minutes?: number
    data_quality?: DatasetQualityReport
  } | null
  tags: string[]
  uploaded_by: number
  created_at: string
  updated_at: string
}

export interface DatasetPreview {
  id: number
  name: string
  columns: string[]
  rows: Record<string, string>[]
  total_rows: number | null
}

export async function getDatasets(token: string): Promise<Dataset[]> {
  return apiFetch<Dataset[]>('/datasets', { token })
}

export async function getDataset(id: number, token: string): Promise<Dataset> {
  return apiFetch<Dataset>(`/datasets/${id}`, { token })
}

export async function getDatasetPreview(
  id: number,
  token: string,
  rows = 100,
): Promise<DatasetPreview> {
  return apiFetch<DatasetPreview>(`/datasets/${id}/preview?rows=${rows}`, { token })
}

export async function uploadDataset(
  file: File,
  meta: { name: string; description?: string; category?: DatasetCategory },
  token: string,
  onProgress?: (pct: number) => void,
): Promise<Dataset> {
  const form = new FormData()
  form.append('file', file)
  form.append('name', meta.name)
  if (meta.description) form.append('description', meta.description)
  form.append('category', meta.category ?? 'OTHER')
  form.append('tags', '[]')

  onProgress?.(10)
  const dataset = await apiFetch<Dataset>('/datasets', {
    method: 'POST',
    body: form,
    token,
  })
  onProgress?.(100)
  return dataset
}

export async function deleteDataset(id: number, token: string): Promise<void> {
  await apiFetch<void>(`/datasets/${id}`, { method: 'DELETE', token })
}

export async function downloadDataset(id: number, token: string): Promise<Blob> {
  return apiFetchBlob(`/datasets/${id}/download`, { token })
}

export async function getDatasetQuality(
  id: number,
  token: string,
): Promise<DatasetQualityReport> {
  return apiFetch<DatasetQualityReport>(`/datasets/${id}/quality`, {
    token,
    cache: 'no-store',
  })
}

export async function checkDatasetQuality(
  id: number,
  token: string,
  payload?: DatasetQualityCheckInput,
): Promise<DatasetQualityReport> {
  return apiFetch<DatasetQualityReport>(`/datasets/${id}/quality`, {
    method: 'POST',
    token,
    body: JSON.stringify(payload ?? { notify: true }),
  })
}
