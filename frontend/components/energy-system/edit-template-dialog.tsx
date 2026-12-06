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
            <DialogTitle className="text-base leading-tight">Edit template</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Rename or recategorize this reusable canvas template.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 px-5 py-4">
          <Form
            id="edit-template-form"
            className="gap-3.5"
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
            <Input
              id="edit-template-name"
              label="Template name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Template name"
              autoFocus
              required
              minLength={1}
              className="h-8 rounded-[7px] text-xs"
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
                className="h-8 w-full"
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

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button type="submit" form="edit-template-form" size="sm" disabled={isPending || !name.trim()} aria-live="polite" className="h-8 rounded-[7px] px-3.5 text-xs">
            {isPending ? 'Saving…' : 'Save'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
