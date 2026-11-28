import { describe, it, expect } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { DatasetUploadDialog } from '@/components/datasets/dataset-upload-dialog'

describe('DatasetUploadDialog', () => {
  it('renders upload prompt text', () => {
    render(
      <DatasetUploadDialog
        open={true}
        token="test-token"
        onClose={() => {}}
        onUploaded={() => {}}
      />,
    )
    expect(screen.getByText(/drag & drop/i)).toBeTruthy()
  })

  it('accepts dropped csv file and shows metadata fields', () => {
    render(
      <DatasetUploadDialog
        open={true}
        token="test-token"
        onClose={() => {}}
        onUploaded={() => {}}
      />,
    )
    const zone = screen.getByRole('button', { name: /Upload dataset/i })
    const file = new File(['a,b\n1,2'], 'energy-demand-2026.csv', { type: 'text/csv' })
    fireEvent.drop(zone, { dataTransfer: { files: [file] } })
    expect(screen.getByDisplayValue('energy-demand-2026')).toBeTruthy()
  })
})
