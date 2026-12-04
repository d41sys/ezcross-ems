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
  Field,
  FieldLabel,
  Form,
  Input,
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from '@/components/ui'
import type { SpatialTemplate } from '@/types/environment-metadata'

interface EditTemplateDialogProps {
  template: SpatialTemplate | null
  onClose: () => void
  onSave: (id: string, name: string, category: 'building' | 'layout') => void
}

const CATEGORIES = [
  { value: 'building', label: 'Building' },
  { value: 'layout', label: 'Layout' },
] as const

export function EditTemplateDialog({ template, onClose, onSave }: EditTemplateDialogProps) {
  const [name, setName] = useState(template?.name ?? '')
  const [category, setCategory] = useState<'building' | 'layout'>(template?.category ?? 'building')
  const [prevTemplate, setPrevTemplate] = useState(template)
  const [isPending, setIsPending] = useState(false)

  if (prevTemplate !== template) {
    setPrevTemplate(template)
    if (template) {
      setName(template.name)
      setCategory(template.category)
    }
  }

  if (!template) return null

  return (
    <Dialog open onOpenChange={(isOpen) => !isOpen && onClose()}>
      <DialogContent size="sm">
        <Form
          onSubmit={async () => {
            const trimmed = name.trim()
            if (!trimmed) return
            setIsPending(true)
            try {
              onSave(template.id, trimmed, category)
            } finally {
              setIsPending(false)
            }
          }}
        >
          <DialogHeader>
            <div className="flex items-center gap-2">
              <BookTemplate size={16} className="text-(--text-soft)" />
              <DialogTitle>Edit template</DialogTitle>
            </div>
          </DialogHeader>

          <DialogBody className="space-y-4 py-4">
            <Input
              id="edit-template-name"
              label="Template name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Template name"
              autoFocus
              required
              minLength={1}
            />
            <Field>
              <FieldLabel htmlFor="edit-template-category">Group</FieldLabel>
              <Select
                value={category}
                onValueChange={(val) => setCategory(val as 'building' | 'layout')}
              >
                <SelectTrigger id="edit-template-category" className="w-full">
                  <SelectValue placeholder="Select group" />
                </SelectTrigger>
                <SelectContent>
                  {CATEGORIES.map((cat) => (
                    <SelectItem key={cat.value} value={cat.value}>
                      {cat.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </DialogBody>

          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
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
