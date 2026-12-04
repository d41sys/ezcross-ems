'use client'

import { useState } from 'react'
import { BookTemplate } from '@/components/ui/solar-icons'
import {
  Dialog,
  DialogBody,
  DialogContent,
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

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && onClose()}>
      <DialogContent size="sm">
        <Form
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
          <DialogHeader>
            <div className="flex items-center gap-2">
              <BookTemplate size={16} className="text-(--text-soft)" />
              <DialogTitle>Save as Template</DialogTitle>
            </div>
          </DialogHeader>

          <DialogBody className="py-4">
            <Input
              id="save-template-name"
              label="Template name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Template name"
              autoFocus
              required
              minLength={1}
            />
          </DialogBody>

          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={isPending}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={isPending || !name.trim()} aria-live="polite">
              {isPending ? 'Saving…' : 'Save'}
            </Button>
          </DialogFooter>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
