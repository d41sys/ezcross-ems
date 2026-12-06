'use client'

import { useState } from 'react'
import { Pencil } from '@/components/ui/solar-icons'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Button,
  Form,
  Input,
} from '@/components/ui'

interface RenameEnvironmentDialogProps {
  open: boolean
  currentName: string
  onClose: () => void
  onSave: (name: string) => void | Promise<void>
  isSaving?: boolean
}

export function RenameEnvironmentDialog({
  open,
  currentName,
  onClose,
  onSave,
  isSaving = false,
}: RenameEnvironmentDialogProps) {
  const [name, setName] = useState(currentName)
  const [wasOpen, setWasOpen] = useState(open)

  if (open && !wasOpen) {
    setWasOpen(true)
    setName(currentName)
  } else if (!open && wasOpen) {
    setWasOpen(false)
  }

  const canSave = Boolean(name.trim() && name.trim() !== currentName && !isSaving)

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && !isSaving && onClose()}>
      <DialogContent
        size="sm"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <Pencil className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Rename environment</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Update the display name for this site.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 px-5 py-4">
          <Form
            id="rename-env-form"
            onSubmit={() => {
              if (canSave) void onSave(name.trim())
            }}
          >
            <Input
              id="rename-env-name"
              label="Environment name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Environment name"
              autoFocus
              required
              minLength={1}
              className="h-8 rounded-[7px] text-xs"
            />
          </Form>
        </DialogBody>

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={isSaving} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button
            type="submit"
            form="rename-env-form"
            size="sm"
            disabled={!canSave}
            loading={isSaving}
            className="h-8 rounded-[7px] px-3.5 text-xs"
          >
            {isSaving ? 'Saving…' : 'Save'}
          </Button>
          {isSaving && <div role="status" aria-live="polite" className="sr-only">Saving environment...</div>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
