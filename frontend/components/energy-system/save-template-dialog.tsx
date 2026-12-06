'use client'

import { useState } from 'react'
import { BookTemplate } from '@/components/ui/solar-icons'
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

interface SaveTemplateDialogProps {
  open: boolean
  onClose: () => void
  onSave: (name: string) => void
}

export function SaveTemplateDialog({ open, onClose, onSave }: SaveTemplateDialogProps) {
  const [name, setName] = useState('')
  const [isPending, setIsPending] = useState(false)
  const [wasOpen, setWasOpen] = useState(open)

  if (open && !wasOpen) {
    setWasOpen(true)
    setName('')
  } else if (!open && wasOpen) {
    setWasOpen(false)
  }

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && !isPending && onClose()}>
      <DialogContent
        size="sm"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <BookTemplate className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Save as template</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Reuse the selected buildings and connections across environments.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 px-5 py-4">
          <Form
            id="save-template-form"
            onSubmit={async () => {
              const trimmed = name.trim()
              if (!trimmed) return
              setIsPending(true)
              try {
                onSave(trimmed)
                setName('')
              } finally {
                setIsPending(false)
              }
            }}
          >
            <Input
              id="save-template-name"
              label="Template name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Residential PV block"
              autoFocus
              required
              minLength={1}
              className="h-8 rounded-[7px] text-xs"
            />
          </Form>
        </DialogBody>

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={isPending} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button type="submit" form="save-template-form" size="sm" disabled={isPending || !name.trim()} aria-live="polite" className="h-8 rounded-[7px] px-3.5 text-xs">
            {isPending ? 'Saving…' : 'Save'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
