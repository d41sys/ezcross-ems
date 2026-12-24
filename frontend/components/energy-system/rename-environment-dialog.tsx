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
      <DialogContent size="sm">
        <DialogHeader icon={<Pencil />}>
          <DialogTitle>Rename environment</DialogTitle>
          <DialogDescription>
            Update the display name for this site.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form
            id="rename-env-form"
            onSubmit={() => {
              if (canSave) void onSave(name.trim())
            }}
          >
            <Input
              id="rename-env-name"
              label="Environment name"
              inputSize="sm"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Environment name"
              autoFocus
              required
              minLength={1}
            />
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={isSaving}>
            Cancel
          </Button>
          <Button
            type="submit"
            form="rename-env-form"
            size="sm"
            disabled={!canSave}
            loading={isSaving}
          >
            {isSaving ? 'Saving…' : 'Save'}
          </Button>
          {isSaving && <div role="status" aria-live="polite" className="sr-only">Saving environment...</div>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
