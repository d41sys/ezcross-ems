'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { UploadCloud } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  Button,
  ConfirmDialog,
  SkeletonTable,
} from '@/components/ui'
import { DatasetTable } from '@/components/datasets/dataset-table'
import { DatasetUploadDialog } from '@/components/datasets/dataset-upload-dialog'
import { DatasetGridEditor } from '@/components/datasets/dataset-grid-editor'
import {
  deleteLibraryDataset,
  getLibraryDataset,
  getLibraryDatasets,
  uploadLibraryDataset,
  type DatasetFileType,
  type DatasetRead,
} from '@/lib/api'
import type { Dataset, DatasetPreview } from '@/lib/api/datasets'

export interface DatasetsTabProps {
  token: string
  workspaceId: number
}

/** Workspace library datasets share the batch-1 dataset UI; adapt the library schema to it. */
function toDataset(d: DatasetRead): Dataset {
  return {
    id: d.id,
    name: d.name,
    description: null,
    file_type: d.file_type,
    category: d.category,
    file_size_bytes: d.file_size_bytes ?? 0,
    row_count: d.row_count,
    metadata_: d.metadata_ as Dataset['metadata_'],
    tags: d.tags,
    uploaded_by: d.uploaded_by,
    created_at: d.created_at,
    updated_at: d.created_at,
  }
}

/** `POST /library/datasets` requires `file_type`; derive it from the extensions the upload dialog accepts. */
function fileTypeOf(fileName: string): DatasetFileType {
  const lower = fileName.toLowerCase()
  if (lower.endsWith('.json')) return 'JSON'
  if (lower.endsWith('.xlsx') || lower.endsWith('.xls')) return 'EXCEL'
  return 'CSV'
}

export function DatasetsTab({ token, workspaceId }: DatasetsTabProps) {
  const [rawDatasets, setRawDatasets] = useState<DatasetRead[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [previewId, setPreviewId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [deleteLoading, setDeleteLoading] = useState(false)

  const [reloadKey, setReloadKey] = useState(0)
  const fetchDatasets = useCallback(() => {
    setLoading(true)
    setError(null)
    setReloadKey((k) => k + 1)
  }, [])

  useEffect(() => {
    let cancelled = false
    getLibraryDatasets(token, workspaceId)
      .then((rows) => {
        if (!cancelled) {
          setRawDatasets(rows)
          setError(null)
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError('Failed to load datasets.')
          setRawDatasets([])
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, workspaceId, reloadKey])

  const datasets = useMemo(() => rawDatasets.map(toDataset), [rawDatasets])
  const previewDataset = datasets.find((d) => d.id === previewId) ?? null
  const deletingDataset = datasets.find((d) => d.id === deletingId) ?? null

  const uploadToLibrary = useCallback(
    async (file: File, meta: { name: string; category: Dataset['category']; description?: string }) => {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('name', meta.name)
      fd.append('file_type', fileTypeOf(file.name))
      fd.append('category', meta.category)
      if (meta.description) fd.append('description', meta.description)
      return toDataset(await uploadLibraryDataset(token, workspaceId, fd))
    },
    [token, workspaceId],
  )

  const loadLibraryPreview = useCallback(
    async (id: number): Promise<DatasetPreview> => {
      const detail = await getLibraryDataset(token, workspaceId, id)
      return {
        id: detail.id,
        name: detail.name,
        columns: detail.preview_columns,
        rows: detail.preview_rows.map((row) =>
          Object.fromEntries(detail.preview_columns.map((col, i) => [col, String(row[i] ?? '')])),
        ),
        total_rows: detail.row_count,
      }
    },
    [token, workspaceId],
  )

  async function handleConfirmDelete() {
    if (deletingId === null) return
    setDeleteLoading(true)
    try {
      await deleteLibraryDataset(token, workspaceId, deletingId)
      setRawDatasets((prev) => prev.filter((d) => d.id !== deletingId))
      setDeletingId(null)
    } catch {
      setError('Failed to delete dataset.')
    } finally {
      setDeleteLoading(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {error && (
        <Alert variant="danger" role="alert">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {loading ? (
        <SkeletonTable rows={5} columns={5} />
      ) : error && datasets.length === 0 ? null : (
        <DatasetTable
          datasets={datasets}
          onEdit={setPreviewId}
          onDelete={setDeletingId}
          action={
            <Button size="sm" onClick={() => setUploadOpen(true)}>
              <UploadCloud data-icon="inline-start" aria-hidden="true" />
              Upload dataset
            </Button>
          }
        />
      )}

      <DatasetUploadDialog
        open={uploadOpen}
        token={token}
        upload={uploadToLibrary}
        onClose={() => setUploadOpen(false)}
        onUploaded={() => {
          setUploadOpen(false)
          void fetchDatasets()
        }}
      />

      {previewDataset && (
        <DatasetGridEditor
          dataset={previewDataset}
          token={token}
          readOnly
          loadPreview={loadLibraryPreview}
          onClose={() => setPreviewId(null)}
        />
      )}

      <ConfirmDialog
        open={deletingId !== null}
        onOpenChange={(open) => {
          if (!open) setDeletingId(null)
        }}
        title="Delete dataset"
        itemKind="Dataset"
        itemName={deletingDataset?.name ?? 'Selected dataset'}
        description="This permanently removes the dataset from the workspace library."
        consequence="Experiments referencing this dataset will no longer be able to access its data."
        confirmLoading={deleteLoading}
        onConfirm={() => void handleConfirmDelete()}
      />
    </div>
  )
}
