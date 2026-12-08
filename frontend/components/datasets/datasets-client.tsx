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
  /** Hide the inline KPI strip when the parent page header already renders stats. */
  hideStats?: boolean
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
  hideStats = false,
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
    <div className="flex flex-col gap-3">
      {error && <Alert variant="danger" description={error} />}
      {!loading && !error && selectedDatasetId !== undefined && !previewDataset && (
        <Alert variant="danger" description="This dataset is not available in your library." />
      )}

      {/* ── Loading state ── */}
      {loading && (
        <div className="flex flex-col gap-3">
          {!hideStats && (
            <Card rounded="xl" className="grid grid-cols-1 divide-y divide-(--border-subtle) overflow-hidden border-(--border-default) bg-(--surface-bg) shadow-none sm:grid-cols-3 sm:divide-x sm:divide-y-0">
              {[0, 1, 2].map((i) => (
                <SkeletonStat key={i} className="min-h-22 justify-between rounded-none border-0" />
              ))}
            </Card>
          )}
          <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
            <SkeletonTable rows={5} columns={5} />
          </div>
        </div>
      )}

      {/* ── Empty state ── */}
      {!loading && !error && !hasDatasets && (
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
          <EmptyState
            variant="dashed"
            size="compact"
            className="py-10"
            icon={<Database />}
            title="No datasets yet"
            description="Upload a time-series CSV file to start using forecasting experiments."
            action={
              <Button
                type="button"
                size="sm"
                className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5"
                onClick={() => onUploadOpenChange(true)}
              >
                <UploadCloud aria-hidden="true" />
                Upload dataset
              </Button>
            }
          />
        </div>
      )}

      {/* ── Populated state ── */}
      {!loading && hasDatasets && (
        <>
          {!hideStats && (
            <Card rounded="xl" className="grid grid-cols-1 divide-y divide-(--border-subtle) overflow-hidden border-(--border-default) bg-(--surface-bg) shadow-none sm:grid-cols-3 sm:divide-x sm:divide-y-0">
              <CardStat className="px-4 py-3.5" label="Total datasets" value={datasets.length} icon={<Database />} />
              <CardStat className="px-4 py-3.5" label="Total volume" value={formatBytes(totalSize)} icon={<FileSpreadsheet />} />
              <CardStat
                className="px-4 py-3.5"
                label="Time-series rows"
                value={totalRows > 0 ? totalRows.toLocaleString() : '—'}
                icon={<Layers />}
              />
            </Card>
          )}

          <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
            <DatasetTable
              datasets={datasets}
              onEdit={setPreviewId}
              onDelete={(id) => {
                const ds = datasets.find((d) => d.id === id)
                if (ds) onRequestDelete(ds)
              }}
              onDownload={(id) => void handleDownload(id)}
            />
          </section>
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
