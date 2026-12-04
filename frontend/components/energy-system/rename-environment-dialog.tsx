'use client'

import { useState } from 'react'
import { Pencil } from '@/components/ui/solar-icons'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Button,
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
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && onClose()}>
      <DialogContent size="sm">
        <DialogHeader>
          <div className="flex items-center gap-2">
            <Pencil size={16} className="text-(--text-soft)" />
            <DialogTitle>Rename environment</DialogTitle>
          </div>
        </DialogHeader>

        <DialogBody className="py-4">
          <Input
            id="rename-env-name"
            label="Environment name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Environment name"
            autoFocus
            required
            minLength={1}
          />
        </DialogBody>

        <DialogFooter className="gap-2">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={!canSave}
            loading={isSaving}
            onClick={() => void onSave(name.trim())}
          >
            {isSaving ? 'Saving...' : 'Save'}
          </Button>
          {isSaving && <div role="status" aria-live="polite" className="sr-only">Saving environment...</div>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
