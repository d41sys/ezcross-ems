import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({
  getLibraryDatasets: vi.fn(),
  getLibraryDataset: vi.fn(),
  deleteLibraryDataset: vi.fn(),
  uploadLibraryDataset: vi.fn(),
}))
vi.mock('@/lib/api', () => api)

import { DatasetsTab } from '@/components/library/datasets-tab'

const UPLOADED = {
  id: 7, workspace_id: 1, name: 'pv-site', file_type: 'CSV', category: 'PV',
  file_path: 'x.csv', file_size_bytes: 10, row_count: 1, tags: [], metadata_: null,
  uploaded_by: 1, created_at: '2026-05-03T10:00:00Z',
}

describe('DatasetsTab', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows the load error instead of the "No datasets yet" empty state when listing fails', async () => {
    api.getLibraryDatasets.mockRejectedValue(new Error('500'))
    render(<DatasetsTab token="t" workspaceId={1} />)
    expect(await screen.findByText('Failed to load datasets.')).toBeTruthy()
    // A failed request says nothing about whether the library is empty.
    expect(screen.queryByText('No datasets yet')).toBeNull()
  })

  it('still shows the empty state when the library really is empty', async () => {
    api.getLibraryDatasets.mockResolvedValue([])
    render(<DatasetsTab token="t" workspaceId={1} />)
    expect(await screen.findByText('No datasets yet')).toBeTruthy()
  })

  it('uploads with the file_type the backend requires and the user-entered description', async () => {
    api.getLibraryDatasets.mockResolvedValue([])
    api.uploadLibraryDataset.mockResolvedValue(UPLOADED)
    render(<DatasetsTab token="t" workspaceId={1} />)
    fireEvent.click((await screen.findAllByRole('button', { name: /^Upload dataset$/i }))[0])

    const zone = await screen.findByRole('button', { name: /File drop zone/i })
    const file = new File(['a,b\n1,2'], 'pv-site.csv', { type: 'text/csv' })
    fireEvent.drop(zone, { dataTransfer: { files: [file] } })
    fireEvent.change(screen.getByLabelText(/Description/i), {
      target: { value: '  Rooftop PV, 2025  ' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^Upload$/ }))

    await waitFor(() => expect(api.uploadLibraryDataset).toHaveBeenCalledTimes(1))
    const fd = api.uploadLibraryDataset.mock.calls[0][2] as FormData
    // POST /library/datasets declares file_type: FileType = Form(...); omitting it is a 422.
    expect(fd.get('file_type')).toBe('CSV')
    expect(fd.get('description')).toBe('Rooftop PV, 2025')
    expect(fd.get('name')).toBe('pv-site')
    expect(fd.get('category')).toBe('PV')
  })

  it('maps spreadsheet and JSON extensions to the backend FileType enum', async () => {
    api.getLibraryDatasets.mockResolvedValue([])
    api.uploadLibraryDataset.mockResolvedValue(UPLOADED)
    render(<DatasetsTab token="t" workspaceId={1} />)
    for (const [fileName, expected] of [['load.xlsx', 'EXCEL'], ['tariff.json', 'JSON']] as const) {
      fireEvent.click((await screen.findAllByRole('button', { name: /^Upload dataset$/i }))[0])
      const zone = await screen.findByRole('button', { name: /File drop zone/i })
      fireEvent.drop(zone, { dataTransfer: { files: [new File(['{}'], fileName)] } })
      fireEvent.click(screen.getByRole('button', { name: /^Upload$/ }))
      await waitFor(() =>
        expect((api.uploadLibraryDataset.mock.calls.at(-1)?.[2] as FormData).get('file_type')).toBe(expected),
      )
      // Empty description is omitted rather than sent as "".
      expect((api.uploadLibraryDataset.mock.calls.at(-1)?.[2] as FormData).has('description')).toBe(false)
    }
  })
})
