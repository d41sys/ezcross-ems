'use client'

import { useState, type ChangeEvent } from 'react'
import { Plus } from '@/components/ui/solar-icons'
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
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

  async function handleCreate() {
    if (!draft.name.trim() || submitting) return
    setSubmitting(true)
    try {
      await onCreateWorkspace({
        name: draft.name.trim(),
        description: draft.description.trim(),
      })
      setDraft({ name: '', description: '' })
      onOpenChange(false)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg">
        <DialogHeader>
          <DialogTitle>Create workspace</DialogTitle>
          <DialogDescription>
            A workspace holds environments, simulations and team access. You become its owner.
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="flex flex-col gap-4">
          <Input
            label="Workspace name"
            aria-label="New workspace name"
            placeholder="e.g. District Lab"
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
            className="min-h-20"
          />
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={!draft.name.trim() || submitting}
            loading={submitting}
            onClick={() => void handleCreate()}
          >
            <Plus aria-hidden="true" />
            Create workspace
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
