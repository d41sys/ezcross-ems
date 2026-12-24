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
      <DialogContent size="md">
        <DialogHeader icon={<FolderOpen />}>
          <DialogTitle>Create workspace</DialogTitle>
          <DialogDescription>
            A workspace holds environments, simulations and team access. You become its owner.
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <Form id="create-workspace-form" onSubmit={() => void handleCreate()} className="gap-3.5">
            {error && <Alert variant="danger" description={error} />}
            <Input
              label="Workspace name"
              aria-label="New workspace name"
              inputSize="sm"
              placeholder="e.g. District Lab"
              autoFocus
              value={draft.name}
              onChange={(e: ChangeEvent<HTMLInputElement>) =>
                setDraft((prev) => ({ ...prev, name: e.target.value }))
              }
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
              className="min-h-20 resize-none text-xs"
            />
          </Form>
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="outline" size="sm" disabled={submitting} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="submit"
            form="create-workspace-form"
            size="sm"
            disabled={!draft.name.trim() || submitting}
            loading={submitting}
          >
            {submitting ? null : <Plus aria-hidden="true" />}
            Create workspace
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
