'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { UploadCloud } from '@/components/ui/solar-icons'
import { DatasetsClient } from '@/components/datasets/datasets-client'
import { RESOURCE_HREF } from '@/components/layout/resource-tabs'
import { Button, ConfirmDialog, PageHeader } from '@/components/ui'
import {
  getDatasets,
  deleteDataset,
  type Dataset,
} from '@/lib/api/datasets'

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

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Datasets"
        actions={
          <Button type="button" size="sm" onClick={() => setUploadOpen(true)}>
            <UploadCloud aria-hidden="true" data-icon="inline-start" />
            Upload dataset
          </Button>
        }
      />
      <DatasetsClient
        datasets={datasets}
        loading={loading}
        error={error}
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
