'use client'

import { useState, type ChangeEvent } from 'react'
import { FolderOpen, Plus } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Form,
  Input,
  Textarea,
} from '@/components/ui'

export interface WorkspaceCreateDraft {
  name: string
  description: string
}

export interface WorkspaceCreateDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreateWorkspace: (data: WorkspaceCreateDraft) => void | Promise<void>
}

export function WorkspaceCreateDialog({
  open,
  onOpenChange,
  onCreateWorkspace,
}: WorkspaceCreateDialogProps) {
  const [draft, setDraft] = useState<WorkspaceCreateDraft>({
    name: '',
    description: '',
  })
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleCreate() {
    if (!draft.name.trim() || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await onCreateWorkspace({
        name: draft.name.trim(),
        description: draft.description.trim(),
      })
      setDraft({ name: '', description: '' })
      onOpenChange(false)
    } catch (err) {
      // Keep the dialog open with the draft so the user can retry.
      setError(err instanceof Error ? err.message : 'Failed to create workspace')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!submitting) onOpenChange(next) }}>
      <DialogContent
        size="md"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <FolderOpen className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Create workspace</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              A workspace holds environments, simulations and team access. You become its owner.
            </DialogDescription>
          </DialogHeader>
        </div>
        <DialogBody className="m-0 px-5 py-4">
          <Form id="create-workspace-form" onSubmit={() => void handleCreate()} className="gap-3.5">
            {error && <Alert variant="danger" description={error} />}
            <Input
              label="Workspace name"
              aria-label="New workspace name"
              placeholder="e.g. District Lab"
              autoFocus
              value={draft.name}
              onChange={(e: ChangeEvent<HTMLInputElement>) =>
                setDraft((prev) => ({ ...prev, name: e.target.value }))
              }
              className="h-8 rounded-[7px] text-xs"
            />
            <Textarea
              label="Description"
              aria-label="New workspace description"
              placeholder="What is this workspace for?"
              value={draft.description}
              onChange={(e: ChangeEvent<HTMLTextAreaElement>) =>
                setDraft((prev) => ({ ...prev, description: e.target.value }))
              }
              rows={3}
              className="min-h-20 resize-none rounded-[7px] text-xs"
            />
          </Form>
        </DialogBody>
        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" disabled={submitting} onClick={() => onOpenChange(false)} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button
            type="submit"
            form="create-workspace-form"
            size="sm"
            disabled={!draft.name.trim() || submitting}
            loading={submitting}
            className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5"
          >
            {submitting ? null : <Plus aria-hidden="true" />}
            Create workspace
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
