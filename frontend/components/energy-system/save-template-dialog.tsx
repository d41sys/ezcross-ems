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

  function handleClose() {
    setName('')
    onClose()
  }

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && handleClose()}>
      <DialogContent size="sm">
        <DialogHeader icon={<BookTemplate />}>
          <DialogTitle>Save as template</DialogTitle>
          <DialogDescription>
            Reuse the selected buildings and connections across environments.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form
            id="save-template-form"
            onSubmit={() => {
              const trimmed = name.trim()
              if (!trimmed) return
              onSave(trimmed)
              setName('')
            }}
          >
            <Input
              id="save-template-name"
              label="Template name"
              inputSize="sm"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Residential PV block"
              autoFocus
              required
              minLength={1}
            />
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={handleClose}>
            Cancel
          </Button>
          <Button type="submit" form="save-template-form" size="sm" disabled={!name.trim()}>
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
