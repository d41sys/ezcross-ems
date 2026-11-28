import { apiFetch } from '@/lib/api/core'

export type DatasetCategory = 'DEMAND' | 'PV' | 'WEATHER' | 'TARIFF' | 'OTHER'
export type FileType = 'CSV' | 'EXCEL' | 'JSON'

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
  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL ?? ''}/api/v1/datasets/${id}/download`,
    { headers: { Authorization: `Bearer ${token}` } },
  )
  if (!res.ok) throw new Error(`Download failed: ${res.status}`)
  return res.blob()
}
