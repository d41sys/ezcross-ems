'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Database, Euro, FileSpreadsheet, LayoutGrid, Layers, UploadCloud } from '@/components/ui/solar-icons'
import { DatasetsClient } from '@/components/datasets/datasets-client'
import { RESOURCE_HREF } from '@/components/layout/resource-tabs'
import { Button, ConfirmDialog, Link, PageHeader } from '@/components/ui'
import {
  getDatasets,
  deleteDataset,
  type Dataset,
} from '@/lib/api/datasets'
import { formatBytes } from '@/lib/utils'

/** The workspace's data files: list, upload, preview and delete. Shown in the Datasets tab. */
export function DatasetsPanel({ datasetId }: { datasetId?: string }) {
  const router = useRouter()
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [datasets, setDatasets] = useState<Dataset[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [uploadOpen, setUploadOpen] = useState(false)

  const [reloadKey, setReloadKey] = useState(0)
  const fetchDatasets = useCallback(() => {
    setReloadKey((k) => k + 1)
  }, [])

  useEffect(() => {
    if (!token) return
    let cancelled = false
    getDatasets(token)
      .then((rows) => {
        if (!cancelled) setDatasets(rows)
      })
      .catch(() => {
        if (!cancelled) setError('Failed to load datasets.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, reloadKey])

  const deletingDataset = deletingId != null
    ? datasets.find((d) => d.id === deletingId) ?? null
    : null

  function handleDelete(dataset: Dataset) {
    setError(null)
    setDeletingId(dataset.id)
  }

  async function handleConfirmDelete() {
    if (deletingId == null) return
    setDeletePending(true)
    try {
      await deleteDataset(deletingId, token)
      setDatasets((prev) => prev.filter((d) => d.id !== deletingId))
    } catch {
      setError('Failed to delete dataset.')
    } finally {
      setDeletePending(false)
      setDeletingId(null)
    }
  }

  // Unknown while loading, and still unknown when that failed: 0 would be a wrong count.
  const known = !loading && !(error && datasets.length === 0)
  const totalSize = datasets.reduce((sum, d) => sum + d.file_size_bytes, 0)
  const totalRows = datasets.reduce((sum, d) => sum + (d.row_count ?? 0), 0)
  const categoryCount = new Set(datasets.map((d) => d.category)).size

  return (
    <div className="flex flex-col gap-3">
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
        <PageHeader
          size="sm"
          title="Datasets"
          description="Upload, preview, and manage measured time-series CSV files for forecasting and optimisation."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button asChild variant="outline" size="sm">
                <Link href="/dashboard/market-prices">
                  <Euro aria-hidden="true" />
                  Fetch Day-Ahead Prices
                </Link>
              </Button>
              <Button type="button" size="sm" onClick={() => setUploadOpen(true)}>
                <UploadCloud aria-hidden="true" />
                Upload dataset
              </Button>
            </div>
          }
          stats={[
            { label: 'Total datasets', value: known ? datasets.length : '–', sublabel: 'In workspace library', icon: <Database />, tone: 'blue' },
            { label: 'Total volume', value: known ? formatBytes(totalSize) : '–', sublabel: 'Stored CSV files', icon: <FileSpreadsheet />, tone: 'success' },
            { label: 'Time-series rows', value: known && totalRows > 0 ? totalRows.toLocaleString() : '–', sublabel: 'Measured data points', icon: <Layers />, tone: 'violet' },
            { label: 'Categories', value: known ? categoryCount : '–', sublabel: 'Demand, PV, tariff & weather', icon: <LayoutGrid />, tone: 'warning' },
          ]}
        />
      </div>

      <DatasetsClient
        datasets={datasets}
        loading={loading}
        error={error}
        hideStats
        onRefresh={() => void fetchDatasets()}
        onRequestDelete={handleDelete}
        uploadOpen={uploadOpen}
        onUploadOpenChange={setUploadOpen}
        selectedDatasetId={datasetId}
        onCloseSelectedDataset={() => router.replace(RESOURCE_HREF.datasets, { scroll: false })}
      />

      <ConfirmDialog
        open={deletingId !== null}
        onOpenChange={(open) => {
          if (!open) setDeletingId(null)
        }}
        title="Delete dataset"
        itemKind="Dataset"
        itemName={deletingDataset?.name ?? 'Selected dataset'}
        description="This permanently removes the dataset and its associated files."
        consequence="Any experiments referencing this dataset will no longer be able to access its data."
        confirmLoading={deletePending}
        onConfirm={() => void handleConfirmDelete()}
      />
    </div>
  )
}
