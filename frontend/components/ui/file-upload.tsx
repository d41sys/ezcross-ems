'use client'

import * as React from 'react'
import { FileText, Upload, UploadCloud, X } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { Button, type ButtonProps } from './button'
import { Text } from './text'

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/* ── useFilePicker: the single native file-input implementation ──────────── */

export interface UseFilePickerOptions {
  /** MIME types or file extensions, e.g. ".csv,text/csv" */
  accept?: string
  multiple?: boolean
  /** Maximum file size in bytes; larger files are rejected with `error` */
  maxSize?: number
  disabled?: boolean
  /** Accessible label of the internal input */
  inputLabel?: string
  id?: string
  name?: string
  /** First accepted file */
  onSelect?: (file: File) => void
  /** All accepted files of one pick / drop */
  onFilesSelect?: (files: File[]) => void
}

export function useFilePicker({
  accept,
  multiple = false,
  maxSize,
  disabled = false,
  inputLabel = 'Upload file',
  id,
  name,
  onSelect,
  onFilesSelect,
}: UseFilePickerOptions) {
  const inputRef = React.useRef<HTMLInputElement | null>(null)
  const [error, setError] = React.useState<string | null>(null)

  const handleFiles = (list: FileList | File[] | null) => {
    if (!list || list.length === 0 || disabled) return
    const files = Array.from(list).slice(0, multiple ? undefined : 1)
    const accepted = maxSize ? files.filter((file) => file.size <= maxSize) : files
    setError(
      accepted.length < files.length && maxSize
        ? `File exceeds the maximum size of ${formatFileSize(maxSize)}.`
        : null
    )
    if (accepted.length === 0) return
    onSelect?.(accepted[0])
    onFilesSelect?.(accepted)
  }

  const open = () => {
    if (!disabled) inputRef.current?.click()
  }

  const input = (
    <input
      ref={inputRef}
      type="file"
      id={id}
      name={name}
      accept={accept}
      multiple={multiple}
      disabled={disabled}
      aria-label={inputLabel}
      tabIndex={-1}
      className="sr-only"
      onChange={(event) => {
        handleFiles(event.target.files)
        event.target.value = ''
      }}
    />
  )

  return { open, input, handleFiles, error }
}

/* ── FileUpload ──────────────────────────────────────────────────────────── */

export interface FileUploadProps extends UseFilePickerOptions {
  /** Action button or dashed dropzone area */
  variant?: 'button' | 'dropzone'
  children?: React.ReactNode
  /** Secondary line inside the dropzone; defaults to accept/max size */
  hint?: React.ReactNode
  className?: string
  buttonVariant?: ButtonProps['variant']
  buttonSize?: ButtonProps['size']
  /** Accessible name of the dropzone (role=button) */
  dropzoneLabel?: string
  buttonClassName?: string
  /** Leading icon of the button variant (defaults to an upload arrow; `null` hides it). */
  icon?: React.ReactNode
  /** List selected files with remove buttons. Defaults to true for dropzone. */
  showFileList?: boolean
}

export function FileUpload({
  variant = 'button',
  children,
  hint,
  className,
  buttonVariant = 'outline',
  buttonSize = 'default',
  dropzoneLabel,
  buttonClassName,
  icon,
  showFileList = variant === 'dropzone',
  onSelect,
  onFilesSelect,
  ...pickerOptions
}: FileUploadProps) {
  const { accept, maxSize, disabled, multiple } = pickerOptions
  const [selectedFiles, setSelectedFiles] = React.useState<File[]>([])
  const [isDragging, setIsDragging] = React.useState(false)

  const picker = useFilePicker({
    ...pickerOptions,
    onSelect,
    onFilesSelect: (files) => {
      setSelectedFiles((prev) => (multiple ? [...prev, ...files] : files))
      onFilesSelect?.(files)
    },
  })

  const removeFile = (index: number) => {
    setSelectedFiles((prev) => prev.filter((_, i) => i !== index))
  }

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      {variant === 'button' ? (
        <Button
          type="button"
          variant={buttonVariant}
          size={buttonSize}
          disabled={disabled}
          className={buttonClassName}
          onClick={picker.open}
        >
          {icon === undefined ? <Upload aria-hidden="true" /> : icon}
          {children ?? 'Choose file'}
        </Button>
      ) : (
        <div
          role="button"
          tabIndex={disabled ? -1 : 0}
          aria-label={dropzoneLabel}
          aria-disabled={disabled || undefined}
          data-slot="file-upload-dropzone"
          data-dragging={isDragging || undefined}
          onClick={picker.open}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              picker.open()
            }
          }}
          onDragOver={(event) => {
            event.preventDefault()
            if (!disabled) setIsDragging(true)
          }}
          onDragLeave={(event) => {
            event.preventDefault()
            setIsDragging(false)
          }}
          onDrop={(event) => {
            event.preventDefault()
            setIsDragging(false)
            picker.handleFiles(event.dataTransfer.files)
          }}
          className={cn(
            'flex cursor-pointer select-none flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-(--border-default) bg-(--surface-bg) p-6 text-center transition-colors duration-150',
            // Hover only tints the border and lifts the surface a hair; the icon disc keeps its own fill.
            'hover:border-(--border-strong) hover:bg-[color-mix(in_oklab,var(--surface-subtle)_40%,var(--surface-bg))]',
            'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
            isDragging && 'border-(--interactive-primary-bg) bg-[color-mix(in_oklab,var(--interactive-selected-bg)_60%,var(--surface-bg))]',
            disabled && 'pointer-events-none cursor-not-allowed opacity-50'
          )}
        >
          <span aria-hidden="true" className="flex size-10 items-center justify-center rounded-full bg-(--surface-subtle) text-(--accent-text)">
            <UploadCloud className="size-5" aria-hidden="true" />
          </span>
          <Text as="span" size="sm" weight="medium" tone="default">
            {children ?? (
              <>
                <Text as="span" tone="brand">Click to upload</Text> or drag and drop
              </>
            )}
          </Text>
          <Text as="span" variant="caption">
            {hint ?? (
              <>
                {accept ? accept : 'Any format'}
                {maxSize ? (
                  <>
                    {' · Max '}
                    <Text as="span" mono>{formatFileSize(maxSize)}</Text>
                  </>
                ) : null}
              </>
            )}
          </Text>
        </div>
      )}

      {picker.input}

      {picker.error && (
        <Text as="p" role="alert" size="xs" weight="medium" tone="danger">
          {picker.error}
        </Text>
      )}

      {showFileList && selectedFiles.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {selectedFiles.map((file, index) => (
            <li
              key={`${file.name}-${index}`}
              className="flex items-center justify-between gap-2 rounded-md border border-(--border-subtle) bg-(--surface-subtle) px-2.5 py-1.5 text-xs text-(--text-default)"
            >
              <span className="flex min-w-0 items-center gap-2">
                <FileText className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
                <Text as="span" truncate weight="medium">{file.name}</Text>
                <Text as="span" mono tone="muted" className="shrink-0">
                  {formatFileSize(file.size)}
                </Text>
              </span>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={`Remove ${file.name}`}
                onClick={() => removeFile(index)}
                className="size-6 shrink-0 text-(--text-muted) hover:text-(--danger-foreground)"
              >
                <X className="size-3" />
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
