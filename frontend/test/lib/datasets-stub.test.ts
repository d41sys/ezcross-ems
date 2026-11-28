import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('@/lib/api/core', () => ({
  apiFetch: vi.fn(),
  ApiError: class ApiError extends Error {
    constructor(public status: number, public body: unknown) {
      super(`API error ${status}`)
    }
  },
}))

import { apiFetch } from '@/lib/api/core'
import {
  getDatasets,
  getDataset,
  deleteDataset,
} from '@/lib/api/datasets'

const mockApiFetch = vi.mocked(apiFetch)

const DATASET_ROW = {
  id: 1,
  name: 'innova.csv',
  description: 'Test dataset',
  file_type: 'CSV',
  category: 'DEMAND',
  file_size_bytes: 123456,
  row_count: 14616,
  metadata_: { columns: ['DateTime', 'Nominatie [kWh]'], first_date: '2024-01-01 00:00:00' },
  tags: [],
  uploaded_by: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('datasets API', () => {
  it('getDatasets returns array', async () => {
    mockApiFetch.mockResolvedValueOnce([DATASET_ROW])
    const result = await getDatasets('token')
    expect(Array.isArray(result)).toBe(true)
    expect(result[0].id).toBe(1)
    expect(result[0].row_count).toBe(14616)
  })

  it('getDataset returns single dataset', async () => {
    mockApiFetch.mockResolvedValueOnce(DATASET_ROW)
    const result = await getDataset(1, 'token')
    expect(result.name).toBe('innova.csv')
    expect(result.category).toBe('DEMAND')
  })

  it('deleteDataset calls DELETE endpoint', async () => {
    mockApiFetch.mockResolvedValueOnce(undefined)
    await deleteDataset(1, 'token')
    expect(mockApiFetch).toHaveBeenCalledWith('/datasets/1', { method: 'DELETE', token: 'token' })
  })
})
