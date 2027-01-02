import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

const toast = vi.hoisted(() => vi.fn())
vi.mock('@/components/ui', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useToast: () => ({ toast }),
}))

import * as datasetsApi from '@/lib/api/datasets'
import { DatasetsClient } from '@/components/datasets/datasets-client'

const props = {
  datasets: [],
  loading: false,
  onRefresh: () => {},
  onRequestDelete: () => {},
  uploadOpen: false,
  onUploadOpenChange: () => {},
}

describe('DatasetsClient', () => {
  it('shows the load error without claiming the library is empty', () => {
    render(<DatasetsClient {...props} error="Failed to load datasets." />)
    expect(screen.getByText('Failed to load datasets.')).toBeTruthy()
    expect(screen.queryByText('No datasets yet')).toBeNull()
  })

  it('shows the empty state when the list loaded and is empty', () => {
    render(<DatasetsClient {...props} error={null} />)
    expect(screen.getByText('No datasets yet')).toBeTruthy()
  })

  it('says so when a download failed', async () => {
    vi.spyOn(datasetsApi, 'downloadDataset').mockRejectedValue(new Error('offline'))
    const dataset: datasetsApi.Dataset = {
      id: 21, name: 'Meter 2024', description: null, file_type: 'CSV', category: 'DEMAND', file_size_bytes: 1024,
      row_count: 8760, metadata_: null, tags: [], uploaded_by: 1,
      created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
    }
    render(<DatasetsClient {...props} datasets={[dataset]} error={null} />)
    fireEvent.click(screen.getAllByRole('button', { name: 'Download Meter 2024' })[0])
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('error', 'Could not download the dataset. Please try again.'),
    )
  })
})
