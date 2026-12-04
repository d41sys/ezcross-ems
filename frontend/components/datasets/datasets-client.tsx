'use client'

import { useState } from 'react'
import { useSession } from 'next-auth/react'
import { Database, FileSpreadsheet, Layers, UploadCloud } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Card,
  CardStat,
  EmptyState,
  SkeletonStat,
  SkeletonTable,
} from '@/components/ui'
import { DatasetTable } from './dataset-table'
import { DatasetUploadDialog } from './dataset-upload-dialog'
import { DatasetGridEditor } from './dataset-grid-editor'
import { downloadDataset, type Dataset } from '@/lib/api/datasets'
import { formatBytes } from '@/lib/utils'

export interface DatasetsClientProps {
  datasets: Dataset[]
  loading: boolean
  error: string | null
  onRefresh: () => void
  onRequestDelete: (dataset: Dataset) => void
  /** Upload dialog state; the page header owns the Upload button. */
  uploadOpen: boolean
  onUploadOpenChange: (open: boolean) => void
  selectedDatasetId?: string
  onCloseSelectedDataset?: () => void
}

export function DatasetsClient({
  datasets,
  loading,
  error,
  onRefresh,
  onRequestDelete,
  uploadOpen,
  onUploadOpenChange,
  selectedDatasetId,
  onCloseSelectedDataset,
}: DatasetsClientProps) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [previewId, setPreviewId] = useState<number | null>(null)

  function handleUploaded(_dataset: Dataset) {
    onUploadOpenChange(false)
    onRefresh()
  }

  async function handleDownload(id: number) {
    try {
      const ds = datasets.find((d) => d.id === id)
      const blob = await downloadDataset(id, token)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = ds?.name ?? `dataset-${id}.csv`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch {
      /* download error is non-critical */
    }
  }

  const previewDataset = datasets.find((dataset) => (
    previewId === null ? String(dataset.id) === selectedDatasetId : dataset.id === previewId
  ))
  const hasDatasets = datasets.length > 0

  const totalSize = datasets.reduce((sum, d) => sum + d.file_size_bytes, 0)
  const totalRows = datasets.reduce((sum, d) => sum + (d.row_count ?? 0), 0)

  return (
    <div className="flex flex-col gap-6">
      {error && <Alert variant="danger" description={error} />}
      {!loading && !error && selectedDatasetId !== undefined && !previewDataset && (
        <Alert variant="danger" description="This dataset is not available in your library." />
      )}

      {/* ── Loading state ── */}
      {loading && (
        <div className="flex flex-col gap-6">
          <Card className="grid grid-cols-1 divide-y divide-(--border-subtle) overflow-hidden sm:grid-cols-3 sm:divide-x sm:divide-y-0">
            {[0, 1, 2].map((i) => (
              <SkeletonStat key={i} className="min-h-28 justify-between rounded-none border-0" />
            ))}
          </Card>
          <SkeletonTable rows={5} columns={5} />
        </div>
      )}

      {/* ── Empty state ── */}
      {!loading && !hasDatasets && (
        <EmptyState
          variant="dashed"
          className="py-12"
          icon={<Database />}
          title="No datasets yet"
          description="Upload a time-series CSV file to start using forecasting experiments."
          action={
            <Button
              type="button"
              onClick={() => onUploadOpenChange(true)}
            >
              <UploadCloud
                size={14}
                aria-hidden="true"
                data-icon="inline-start"
              />
              Upload dataset
            </Button>
          }
        />
      )}

      {/* ── Populated state ── */}
      {!loading && hasDatasets && (
        <>
          {/* KPI summary: one card split by hairlines */}
          <Card className="grid grid-cols-1 divide-y divide-(--border-subtle) overflow-hidden sm:grid-cols-3 sm:divide-x sm:divide-y-0">
            <CardStat className="min-h-28 p-5" label="Total datasets" value={datasets.length} icon={<Database />} />
            <CardStat className="min-h-28 p-5" label="Total volume" value={formatBytes(totalSize)} icon={<FileSpreadsheet />} />
            <CardStat
              className="min-h-28 p-5"
              label="Time-series rows"
              value={totalRows > 0 ? totalRows.toLocaleString() : '—'}
              icon={<Layers />}
            />
          </Card>

          <DatasetTable
            datasets={datasets}
            onEdit={setPreviewId}
            onDelete={(id) => {
              const ds = datasets.find((d) => d.id === id)
              if (ds) onRequestDelete(ds)
            }}
            onDownload={(id) => void handleDownload(id)}
          />
        </>
      )}

      {/* ── Upload Dialog ── */}
      <DatasetUploadDialog
        open={uploadOpen}
        token={token}
        onClose={() => onUploadOpenChange(false)}
        onUploaded={handleUploaded}
      />

      {/* ── Detail & Grid Editor ── */}
      {previewDataset && (
        <DatasetGridEditor
          dataset={previewDataset}
          token={token}
          readOnly
          onClose={() => {
            setPreviewId(null)
            if (selectedDatasetId !== undefined) onCloseSelectedDataset?.()
          }}
        />
      )}
    </div>
  )
}
