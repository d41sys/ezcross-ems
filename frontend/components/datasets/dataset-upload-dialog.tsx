'use client'

import { useState, type ChangeEvent } from 'react'
import { FileText, X } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Collapse,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FieldLabel,
  FileUpload,
  Input,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
  Textarea,
} from '@/components/ui'
import { uploadDataset, type Dataset, type DatasetCategory } from '@/lib/api/datasets'
import { formatBytes } from '@/lib/utils'
import { useFocusTrap } from '@/hooks/use-focus-trap'

export interface DatasetUploadDialogProps {
  open: boolean
  token: string
  onClose: () => void
  onUploaded: (dataset: Dataset) => void
  /** Overrides the default global `/datasets` upload (e.g. workspace library uploads). */
  upload?: (
    file: File,
    meta: { name: string; category: DatasetCategory; description?: string },
    onProgress: (pct: number) => void,
  ) => Promise<Dataset>
}

const CATEGORIES: DatasetCategory[] = ['DEMAND', 'PV', 'WEATHER', 'TARIFF', 'OTHER']

export function DatasetUploadDialog({
  open,
  token,
  onClose,
  onUploaded,
  upload,
}: DatasetUploadDialogProps) {
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [category, setCategory] = useState<DatasetCategory>('OTHER')
  const [description, setDescription] = useState('')
  const [progress, setProgress] = useState<number | null>(null)
  const [uploading, setUploading] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const focusTrapRef = useFocusTrap(open)

  function resetState() {
    setFile(null)
    setName('')
    setCategory('OTHER')
    setDescription('')
    setProgress(null)
    setUploading(false)
    setErrorMsg(null)
  }

  function handleClose() {
    if (uploading) return
    resetState()
    onClose()
  }

  function selectFile(selected: File) {
    setFile(selected)
    setErrorMsg(null)
    setName(selected.name.replace(/\.[^.]+$/, ''))

    const lower = selected.name.toLowerCase()
    if (lower.includes('demand') || lower.includes('load')) {
      setCategory('DEMAND')
    } else if (lower.includes('pv') || lower.includes('solar')) {
      setCategory('PV')
    } else if (lower.includes('weather') || lower.includes('meteo') || lower.includes('temp')) {
      setCategory('WEATHER')
    } else if (lower.includes('tariff') || lower.includes('price') || lower.includes('epex')) {
      setCategory('TARIFF')
    }
  }

  async function handleUpload() {
    if (!file || !name.trim()) return
    setUploading(true)
    setErrorMsg(null)
    setProgress(15)

    try {
      const meta = {
        name: name.trim(),
        category,
        description: description.trim() || undefined,
      }
      const onProgress = (pct: number) => setProgress(pct)
      const dataset = upload
        ? await upload(file, meta, onProgress)
        : await uploadDataset(file, meta, token, onProgress)
      resetState()
      onUploaded(dataset)
    } catch (err) {
      setErrorMsg(
        err instanceof Error
          ? err.message
          : 'Upload failed. Please check the file and try again.',
      )
      setProgress(null)
      setUploading(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(isOpen) => { if (!isOpen) handleClose() }}>
      <DialogContent ref={focusTrapRef} size="lg" className="gap-5">
        <DialogHeader>
          <Text variant="eyebrow" tone="muted">Dataset</Text>
          <DialogTitle>Upload dataset</DialogTitle>
          <DialogDescription>
            Import a CSV file to use in forecasting experiments.
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="space-y-4">
          {errorMsg && (
            <Alert variant="danger" description={errorMsg} />
          )}

          <div>
          <Collapse open={!file} innerClassName="-m-1 p-1">
            <FileUpload
              variant="dropzone"
              dropzoneLabel="Upload dataset — File drop zone — click or drop a file"
              inputLabel="Upload CSV file"
              accept=".csv,text/csv,.xlsx,.xls,.json"
              maxSize={500 * 1024 * 1024}
              showFileList={false}
              onSelect={selectFile}
              hint={
                <Text variant="caption" tone="muted">
                  Max <Text as="span" mono>500 MB</Text> · CSV format
                </Text>
              }
            >
              <Text>
                Drag &amp; drop a CSV file here, or{' '}
                <Text as="span" tone="brand">
                  click to browse
                </Text>
              </Text>
            </FileUpload>
          </Collapse>

          <Collapse open={Boolean(file)} innerClassName="-m-1 p-1">
            {file && (
            <div className="flex items-center gap-3 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-3.5 py-2.5">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-md bg-(--surface-default)">
                <FileText className="size-4 text-(--text-soft)" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1">
                <Text size="sm" weight="semibold" tone="default" truncate>
                  {file.name}
                </Text>
                <Text mono variant="caption" tone="muted">
                  {formatBytes(file.size)}
                </Text>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Remove selected file"
                onClick={() => {
                  setFile(null)
                  setName('')
                  setErrorMsg(null)
                }}
              >
                <X className="size-3.5" aria-hidden="true" />
              </Button>
            </div>
            )}

            <div className="flex flex-col gap-4 pt-5">
              <Input
                id="upload-name"
                type="text"
                label="Name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Dataset name"
              />

              <div className="flex flex-col gap-1.5">
                <FieldLabel htmlFor="upload-category">Category</FieldLabel>
                <Select value={category} onValueChange={(v) => setCategory(v as DatasetCategory)}>
                  <SelectTrigger id="upload-category">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CATEGORIES.map((cat) => (
                      <SelectItem key={cat} value={cat}>
                        {cat}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <Textarea
                id="upload-description"
                label="Description"
                hint="Optional"
                value={description}
                onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setDescription(e.target.value)}
                placeholder="Short description of this dataset"
                rows={2}
                className="resize-none"
              />
            </div>
          </Collapse>
          </div>

          {progress !== null && (
            <Progress value={progress} size="sm" aria-label="Upload progress" />
          )}
        </DialogBody>

        <DialogFooter className="mt-2">
          <Button
            type="button"
            variant="secondary"
            shape="pill"
            disabled={uploading}
            onClick={handleClose}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="default"
            shape="pill"
            disabled={!file || !name.trim() || uploading}
            loading={uploading}
            onClick={() => void handleUpload()}
          >
            {uploading ? 'Uploading…' : 'Upload'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
