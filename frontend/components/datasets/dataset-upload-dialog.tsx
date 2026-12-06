'use client'

import { useState, type ChangeEvent } from 'react'
import { FileText, UploadCloud, X } from '@/components/ui/solar-icons'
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
      <DialogContent
        ref={focusTrapRef}
        size="lg"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <UploadCloud className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Upload dataset</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Import a CSV file to use in forecasting experiments.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 space-y-4 px-5 py-4">
          {errorMsg && (
            <Alert variant="danger" size="compact" description={errorMsg} />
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
            <div className="flex items-center gap-3 rounded-[9px] border border-(--border-subtle) bg-(--surface-subtle)/60 px-3.5 py-2.5">
              <div className="flex size-8 shrink-0 items-center justify-center rounded-[7px] border border-(--border-subtle) bg-(--surface-bg)">
                <FileText className="size-4 text-(--accent-text)" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1">
                <Text size="xs" weight="semibold" tone="default" truncate>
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

            <div className="flex flex-col gap-3.5 pt-4">
              <Input
                id="upload-name"
                type="text"
                label="Name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Dataset name"
                className="h-8 rounded-[7px] text-xs"
              />

              <div className="flex flex-col gap-1.5">
                <FieldLabel htmlFor="upload-category" className="text-xs font-medium text-(--text-soft)">Category</FieldLabel>
                <Select value={category} onValueChange={(v) => setCategory(v as DatasetCategory)}>
                  <SelectTrigger id="upload-category" className="h-8 rounded-[7px] text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CATEGORIES.map((cat) => (
                      <SelectItem key={cat} value={cat} className="text-xs">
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
                className="resize-none rounded-[7px] text-xs"
              />
            </div>
          </Collapse>
          </div>

          {progress !== null && (
            <Progress value={progress} size="sm" aria-label="Upload progress" />
          )}
        </DialogBody>

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={uploading}
            onClick={handleClose}
            className="h-8 rounded-[7px] px-3 text-xs"
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="default"
            size="sm"
            disabled={!file || !name.trim() || uploading}
            loading={uploading}
            onClick={() => void handleUpload()}
            className="h-8 rounded-[7px] px-3.5 text-xs"
          >
            {uploading ? 'Uploading…' : 'Upload'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
