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
  Field,
  FieldLabel,
  Form,
  Input,
  ToggleGroup,
  ToggleGroupItem,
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
        <DialogHeader icon={<BookTemplate />}>
          <DialogTitle>Edit template</DialogTitle>
          <DialogDescription>
            Rename or recategorize this reusable canvas template.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form
            id="edit-template-form"
            className="gap-3.5"
            onSubmit={() => {
              const trimmed = name.trim()
              if (!trimmed) return
              onSave(template.id, trimmed, category)
            }}
          >
            <Input
              id="edit-template-name"
              label="Template name"
              inputSize="sm"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Template name"
              autoFocus
              required
              minLength={1}
            />
            <Field className="gap-1.5">
              <FieldLabel className="text-xs font-medium text-(--text-soft)">Group</FieldLabel>
              <ToggleGroup
                type="single"
                size="sm"
                equalWidth
                value={category}
                onValueChange={(val) => {
                  if (val) setCategory(val as 'building' | 'layout')
                }}
                aria-label="Template group"
                className="w-full"
              >
                {CATEGORIES.map((cat) => (
                  <ToggleGroupItem key={cat.value} value={cat.value} className="text-xs">
                    {cat.label}
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
            </Field>
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="edit-template-form" size="sm" disabled={!name.trim()}>
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
