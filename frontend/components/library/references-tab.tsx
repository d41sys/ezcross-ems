'use client'

import { useEffect, useMemo, useState } from 'react'
import {
  BarChart3,
  BookOpen,
  ExternalLink,
  FileText,
  LayoutGrid,
  Link2,
  List,
  Plus,
  StickyNote,
  Trash2,
  X,
  type LucideIcon,
} from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  DataPagination,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  FieldLabel,
  FileUpload,
  Input,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SkeletonCard,
  SkeletonTable,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Textarea,
  ToggleGroup,
  ToggleGroupItem,
  Toolbar,
  ToolbarActions,
  ToolbarFilters,
  ToolbarSearch,
} from '@/components/ui'
import {
  createLibraryReference,
  deleteLibraryReference,
  getLibraryReferences,
  type ReferenceRead,
  type ReferenceType,
} from '@/lib/api'
import { formatDate } from '@/lib/formatters'

export interface ReferencesTabProps {
  token: string
  workspaceId: number
}

const REF_TYPES: ReferenceType[] = ['PAPER', 'REPORT', 'LINK', 'NOTE']

const REF_VARIANT: Record<ReferenceType, 'brand' | 'info' | 'success' | 'neutral'> = {
  PAPER: 'brand',
  REPORT: 'info',
  LINK: 'success',
  NOTE: 'neutral',
}

const REF_LABEL: Record<ReferenceType, string> = {
  PAPER: 'Paper',
  REPORT: 'Report',
  LINK: 'Link',
  NOTE: 'Note',
}

const REF_ICON: Record<ReferenceType, LucideIcon> = {
  PAPER: BookOpen,
  REPORT: BarChart3,
  LINK: Link2,
  NOTE: StickyNote,
}

interface CreateReferenceDialogProps {
  open: boolean
  token: string
  workspaceId: number
  onClose: () => void
  onCreated: (ref: ReferenceRead) => void
}

function CreateReferenceDialog({
  open,
  token,
  workspaceId,
  onClose,
  onCreated,
}: CreateReferenceDialogProps) {
  const [name, setName] = useState('')
  const [refType, setRefType] = useState<ReferenceType>('PAPER')
  const [url, setUrl] = useState('')
  const [authors, setAuthors] = useState('')
  const [year, setYear] = useState('')
  const [doi, setDoi] = useState('')
  const [description, setDescription] = useState('')
  const [tagsInput, setTagsInput] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  function resetFields() {
    setName('')
    setRefType('PAPER')
    setUrl('')
    setAuthors('')
    setYear('')
    setDoi('')
    setDescription('')
    setTagsInput('')
    setFile(null)
    setError('')
    setLoading(false)
  }

  function handleCloseDialog() {
    if (loading) return
    resetFields()
    onClose()
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!name.trim()) {
      setError('Name is required')
      return
    }
    setError('')
    setLoading(true)

    try {
      const fd = new FormData()
      fd.append('name', name.trim())
      fd.append('ref_type', refType)
      if (url.trim()) fd.append('url', url.trim())
      if (authors.trim()) fd.append('authors', authors.trim())
      if (year.trim()) fd.append('year', year.trim())
      if (doi.trim()) fd.append('doi', doi.trim())
      if (description.trim()) fd.append('description', description.trim())
      const tags = tagsInput
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean)
      if (tags.length > 0) fd.append('tags', JSON.stringify(tags))
      if (file) fd.append('file', file)

      const result = await createLibraryReference(token, workspaceId, fd)
      resetFields()
      onCreated(result)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create reference')
      setLoading(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && handleCloseDialog()}>
      <DialogContent
        size="md"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <BookOpen className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Add reference</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Add research papers, technical reports, links, or documentation.
            </DialogDescription>
          </DialogHeader>
        </div>

        <form id="create-reference-form" onSubmit={handleSubmit}>
          <DialogBody className="m-0 flex max-h-[calc(100dvh-15rem)] flex-col gap-3.5 px-5 py-4">
            <div className="grid gap-3 sm:grid-cols-[1.5fr_1fr]">
              <Input
                label="Name"
                required
                placeholder="e.g. EN 15232 — Building automation"
                value={name}
                onChange={(e) => setName(e.target.value)}
                error={error && !name.trim() ? error : undefined}
                className="h-8 rounded-[7px] text-xs"
              />

              <div className="flex flex-col gap-1.5">
                <FieldLabel htmlFor="reference-type-select" className="text-xs font-medium text-(--text-soft)">Type *</FieldLabel>
                <Select
                  value={refType}
                  onValueChange={(v) => setRefType(v as ReferenceType)}
                >
                  <SelectTrigger id="reference-type-select" aria-label="Reference type" className="h-8 rounded-[7px] text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {REF_TYPES.map((t) => (
                      <SelectItem key={t} value={t} className="text-xs">
                        {REF_LABEL[t]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-[1.5fr_1fr]">
              <Input
                label="URL"
                type="url"
                placeholder="https://…"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                className="h-8 rounded-[7px] text-xs"
              />
              <Input
                label="DOI"
                placeholder="10.xxxx/…"
                value={doi}
                onChange={(e) => setDoi(e.target.value)}
                className="h-8 rounded-[7px] font-mono text-xs"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Authors"
                placeholder="Smith et al."
                value={authors}
                onChange={(e) => setAuthors(e.target.value)}
                className="h-8 rounded-[7px] text-xs"
              />
              <Input
                label="Year"
                type="number"
                min={1900}
                max={2100}
                placeholder="2024"
                value={year}
                onChange={(e) => setYear(e.target.value)}
                className="h-8 rounded-[7px] font-mono text-xs tabular-nums"
              />
            </div>

            <Textarea
              label="Description"
              rows={3}
              placeholder="Short summary or notes…"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="resize-none rounded-[7px] text-xs"
            />

            <Input
              label="Tags (comma-separated)"
              placeholder="e.g. standard, HVAC, dynamic-tariffs"
              value={tagsInput}
              onChange={(e) => setTagsInput(e.target.value)}
              className="h-8 rounded-[7px] text-xs"
            />

            <div className="flex flex-col gap-1.5">
              <FieldLabel className="text-xs font-medium text-(--text-soft)">PDF / Attachment (optional)</FieldLabel>
              <div className="flex items-center gap-2">
                <FileUpload
                  variant="button"
                  id="reference-file"
                  inputLabel="PDF / Attachment"
                  accept=".pdf,.doc,.docx"
                  buttonVariant="outline"
                  buttonSize="sm"
                  onSelect={setFile}
                >
                  <FileText className="size-3.5" aria-hidden="true" />
                  {file ? file.name : 'Browse…'}
                </FileUpload>
                {file && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={() => setFile(null)}
                    aria-label="Remove file"
                    className="size-7 rounded-[6px]"
                  >
                    <X className="size-3.5" aria-hidden="true" />
                  </Button>
                )}
              </div>
            </div>

            {error && name.trim() && (
              <Alert variant="danger" size="compact" role="alert" description={error} />
            )}
          </DialogBody>

          <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleCloseDialog}
              disabled={loading}
              className="h-8 rounded-[7px] px-3 text-xs"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              loading={loading}
              variant="default"
              size="sm"
              aria-label="Save reference"
              className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5"
            >
              {loading ? null : <Plus data-icon="inline-start" aria-hidden="true" />}
              Add reference
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function ReferencesTab({ token, workspaceId }: ReferencesTabProps) {
  const [references, setReferences] = useState<ReferenceRead[]>([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [refType, setRefType] = useState<ReferenceType | 'ALL'>('ALL')
  const [view, setView] = useState<'table' | 'grid'>('table')
  const [page, setPage] = useState(1)
  const [showAdd, setShowAdd] = useState(false)
  const [deletingRef, setDeletingRef] = useState<ReferenceRead | null>(null)
  const [deleteLoading, setDeleteLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    getLibraryReferences(token, workspaceId)
      .then((result) => {
        if (!cancelled) setReferences(result)
      })
      .catch(() => {
        if (!cancelled) setReferences([])
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, workspaceId])

  const filtered = useMemo(() => {
    return references.filter((ref) => {
      if (search.trim()) {
        const q = search.toLowerCase()
        const matchesName = ref.name.toLowerCase().includes(q)
        const matchesAuthors = ref.authors?.toLowerCase().includes(q) ?? false
        const matchesDesc = ref.description?.toLowerCase().includes(q) ?? false
        const matchesTags = ref.tags.some((t) => t.toLowerCase().includes(q))
        if (!matchesName && !matchesAuthors && !matchesDesc && !matchesTags) {
          return false
        }
      }
      if (refType !== 'ALL' && ref.ref_type !== refType) {
        return false
      }
      return true
    })
  }, [references, search, refType])

  const pageSize = 9
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const safePage = Math.min(page, pageCount)
  const paginated = useMemo(() => {
    const start = (safePage - 1) * pageSize
    return filtered.slice(start, start + pageSize)
  }, [filtered, safePage, pageSize])

  function handleDelete(ref: ReferenceRead) {
    setDeletingRef(ref)
  }

  async function handleConfirmDelete() {
    if (!deletingRef) return
    setDeleteLoading(true)
    try {
      await deleteLibraryReference(token, workspaceId, deletingRef.id)
      setReferences((prev) => prev.filter((r) => r.id !== deletingRef.id))
      setDeletingRef(null)
    } catch {
      // Keep dialog open on error
    } finally {
      setDeleteLoading(false)
    }
  }

  const addAction = (
    <Button size="sm" onClick={() => setShowAdd(true)}>
      <Plus data-icon="inline-start" aria-hidden="true" />
      Add reference
    </Button>
  )

  return (
    <div className="flex flex-col gap-4">
      {(loading || references.length > 0) && (
        <Toolbar aria-label="Reference filters">
          <ToolbarSearch
            value={search}
            onValueChange={(val) => {
              setSearch(val)
              setPage(1)
            }}
            placeholder="Search references…"
            aria-label="Search references"
          />

          <ToolbarFilters>
            <Select
              value={refType}
              onValueChange={(v) => {
                setRefType(v as ReferenceType | 'ALL')
                setPage(1)
              }}
            >
              <SelectTrigger className="w-36" aria-label="Filter by reference type">
                <SelectValue placeholder="All types" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All types</SelectItem>
                {REF_TYPES.map((t) => (
                  <SelectItem key={t} value={t}>
                    {REF_LABEL[t]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </ToolbarFilters>

          <ToolbarActions>
            <ToggleGroup
              type="single"
              size="sm"
              value={view}
              onValueChange={(v) => {
                if (v) setView(v as 'table' | 'grid')
              }}
              aria-label="View layout"
            >
              <ToggleGroupItem value="table" aria-label="Table view">
                <List aria-hidden="true" />
              </ToggleGroupItem>
              <ToggleGroupItem value="grid" aria-label="Grid view">
                <LayoutGrid aria-hidden="true" />
              </ToggleGroupItem>
            </ToggleGroup>

            {addAction}
          </ToolbarActions>
        </Toolbar>
      )}

      {loading ? (
        view === 'table' ? (
          <SkeletonTable rows={5} columns={6} />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {Array.from({ length: 3 }).map((_, i) => (
              <SkeletonCard key={i} />
            ))}
          </div>
        )
      ) : references.length === 0 ? (
        <EmptyState
          variant="dashed"
          icon={<BookOpen className="size-6" strokeWidth={1.5} />}
          title="No references yet"
          description="Add research papers, technical reports, links, or notes to build a shared knowledge base."
          action={addAction}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<BookOpen />}
          title="No matching references"
          description="Adjust the search or filters."
        />
      ) : view === 'table' ? (
        <div className="flex flex-col gap-4">
          <Table framed aria-label="References table">
            <TableHeader>
              <TableRow>
                <TableHead className="w-28">Type</TableHead>
                <TableHead>Title</TableHead>
                <TableHead>Authors</TableHead>
                <TableHead>Year</TableHead>
                <TableHead>Tags</TableHead>
                <TableHead>Added</TableHead>
                <TableHead className="w-20 text-right">
                  <Text as="span" className="sr-only">Actions</Text>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {paginated.map((ref) => {
                const linkHref =
                  ref.url ??
                  (ref.file_path
                    ? `/api/v1/library/references/${ref.id}/file`
                    : undefined)

                return (
                  <TableRow key={ref.id}>
                    <TableCell>
                      <Badge variant={REF_VARIANT[ref.ref_type]} size="sm" icon={REF_ICON[ref.ref_type]}>
                        {REF_LABEL[ref.ref_type]}
                      </Badge>
                    </TableCell>

                    <TableCell>
                      <Text weight="medium" truncate className="max-w-sm">
                        {ref.name}
                      </Text>
                      {ref.description && (
                        <Text size="xs" tone="muted" truncate className="max-w-sm">
                          {ref.description}
                        </Text>
                      )}
                    </TableCell>

                    <TableCell>
                      <Text size="sm" tone="soft" truncate className="max-w-48">
                        {ref.authors || '—'}
                      </Text>
                    </TableCell>

                    <TableCell>
                      <Text mono size="sm" tone="soft">
                        {ref.year ?? '—'}
                      </Text>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-1 whitespace-nowrap">
                        {ref.tags.slice(0, 2).map((tag) => (
                          <Badge key={tag} size="sm" variant="neutral">
                            {tag}
                          </Badge>
                        ))}
                        {ref.tags.length > 2 && (
                          <Text mono size="xs" tone="muted">
                            +{ref.tags.length - 2}
                          </Text>
                        )}
                      </div>
                    </TableCell>

                    <TableCell>
                      <Text mono size="sm" tone="soft" className="whitespace-nowrap">
                        {formatDate(ref.created_at)}
                      </Text>
                    </TableCell>

                    <TableCell className="text-right">
                      <div className="flex items-center justify-end gap-1">
                        {linkHref && (
                          <Link
                            href={linkHref}
                            external
                            showExternalIcon={false}
                            aria-label={`Open link for ${ref.name}`}
                            className="inline-flex size-7 items-center justify-center rounded-md text-(--text-muted) hover:text-(--text-default) hover:bg-(--surface-hover) transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          >
                            <ExternalLink className="size-4" aria-hidden="true" />
                          </Link>
                        )}
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          onClick={() => handleDelete(ref)}
                          aria-label={`Delete reference ${ref.name}`}
                          className="text-(--text-muted) hover:text-(--danger-foreground) hover:bg-(--danger-surface)"
                        >
                          <Trash2 className="size-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <div
            className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4"
            role="list"
            aria-label="References list"
          >
            {paginated.map((ref) => {
              const linkHref =
                ref.url ??
                (ref.file_path
                  ? `/api/v1/library/references/${ref.id}/file`
                  : undefined)

              return (
                <Card key={ref.id} as="div" role="listitem">
                  <CardHeader className="flex flex-row items-start justify-between gap-2 pb-2">
                    <div className="min-w-0 flex-1">
                      <CardTitle className="truncate text-sm font-medium">
                        {ref.name}
                      </CardTitle>
                      {(ref.authors || ref.year) && (
                        <Text size="xs" tone="muted" className="mt-0.5 truncate">
                          {ref.authors}
                          {ref.authors && ref.year ? ' · ' : null}
                          {ref.year ? (
                            <Text as="span" mono>
                              {ref.year}
                            </Text>
                          ) : null}
                        </Text>
                      )}
                    </div>
                    <Badge variant={REF_VARIANT[ref.ref_type]} size="sm" icon={REF_ICON[ref.ref_type]}>
                      {REF_LABEL[ref.ref_type]}
                    </Badge>
                  </CardHeader>

                  <CardContent className="pt-2 flex flex-col gap-3">
                    {ref.description && (
                      <Text size="xs" tone="soft" className="line-clamp-2">
                        {ref.description}
                      </Text>
                    )}

                    {ref.tags.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {ref.tags.slice(0, 3).map((tag) => (
                          <Badge key={tag} size="sm" variant="neutral">
                            {tag}
                          </Badge>
                        ))}
                        {ref.tags.length > 3 && (
                          <Text mono size="xs" tone="muted">
                            +{ref.tags.length - 3}
                          </Text>
                        )}
                      </div>
                    )}

                    <div className="flex items-center justify-between border-t border-(--border-subtle) pt-2">
                      <Text mono size="xs" tone="muted">
                        {formatDate(ref.created_at)}
                      </Text>
                      <div className="flex items-center gap-1">
                        {linkHref && (
                          <Link
                            href={linkHref}
                            external
                            showExternalIcon={false}
                            aria-label={`Open link for ${ref.name}`}
                            className="inline-flex size-7 items-center justify-center rounded-md text-(--text-muted) hover:text-(--text-default) hover:bg-(--surface-hover)"
                          >
                            <ExternalLink className="size-3.5" aria-hidden="true" />
                          </Link>
                        )}
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          onClick={() => handleDelete(ref)}
                          aria-label={`Delete reference ${ref.name}`}
                          className="size-7 text-(--text-muted) hover:text-(--danger-foreground) hover:bg-(--danger-surface)"
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  </CardContent>
                </Card>
              )
            })}
          </div>
        </div>
      )}

      {!loading && filtered.length > 0 && (
        <DataPagination
          page={safePage}
          pageCount={pageCount}
          onPageChange={setPage}
          total={filtered.length}
          pageSize={pageSize}
          itemLabel="references"
        />
      )}

      <CreateReferenceDialog
        open={showAdd}
        token={token}
        workspaceId={workspaceId}
        onClose={() => setShowAdd(false)}
        onCreated={(newRef) => {
          setReferences((prev) => [newRef, ...prev])
          setShowAdd(false)
        }}
      />

      <ConfirmDialog
        open={deletingRef !== null}
        onOpenChange={(open) => {
          if (!open) setDeletingRef(null)
        }}
        title="Delete reference"
        itemKind="Reference"
        itemName={deletingRef?.name ?? 'Selected reference'}
        description="This will remove the reference from the shared library."
        consequence="Team members will no longer see this reference in the workspace."
        confirmLoading={deleteLoading}
        onConfirm={handleConfirmDelete}
      />
    </div>
  )
}
