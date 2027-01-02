'use client'

import { useState } from 'react'
import { Users } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Button,
  Checkbox,
  EmptyState,
  Form,
  Input,
  FieldLabel,
  FieldLegend,
  FieldSet,
  Text,
  SlidingHighlight,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { createLec, addBuildingToLec, updateLec, type Building, type LEC } from '@/lib/api/environments'

interface CreateLecDialogProps {
  open: boolean
  envId: number
  token: string
  buildings: Building[]
  onClose: () => void
  onSuccess: () => void
}

export function CreateLecDialog({
  open,
  envId,
  token,
  buildings,
  onClose,
  onSuccess,
}: CreateLecDialogProps) {
  const [name, setName] = useState('')
  const [capacity, setCapacity] = useState('500')
  const [selectedBuildingIds, setSelectedBuildingIds] = useState<number[]>([])
  /** Created, but not all its buildings were added yet: a retry goes on with this one. */
  const [created, setCreated] = useState<LEC | null>(null)
  const [isPending, setIsPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function resetForm() {
    setName('')
    setCapacity('500')
    setSelectedBuildingIds([])
    setCreated(null)
    setError(null)
  }

  function handleClose() {
    if (created) resetForm()
    onClose()
  }

  async function handleSubmit() {
    if (!name.trim()) {
      setError('Name is required')
      return
    }
    if (selectedBuildingIds.length === 0) {
      setError('Select at least one building')
      return
    }

    setIsPending(true)
    setError(null)

    try {
      const details = { name: name.trim(), transformer_capacity_kw: parseFloat(capacity) || 500 }
      const lec = created ? await updateLec(token, created.id, details) : await createLec(token, envId, details)
      setCreated(lec)
      try {
        await Promise.all(selectedBuildingIds.map((buildingId) => addBuildingToLec(token, lec.id, buildingId)))
      } finally {
        // It exists, also when a building could not be added.
        onSuccess()
      }

      resetForm()
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create LEC')
    } finally {
      setIsPending(false)
    }
  }

  function toggleBuilding(buildingId: number) {
    setSelectedBuildingIds((prev) =>
      prev.includes(buildingId)
        ? prev.filter((id) => id !== buildingId)
        : [...prev, buildingId]
    )
  }

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && !isPending && handleClose()}>
      <DialogContent size="sm" className="sm:max-w-md">
        <DialogHeader icon={<Users />}>
          <DialogTitle>New energy community</DialogTitle>
          <DialogDescription>
            Group buildings under a shared transformer and local energy tariff.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form id="create-lec-form" onSubmit={handleSubmit} className="gap-3.5">
            {error && (
              <Alert variant="danger" size="compact">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <Input
              id="lec-name"
              label="Community name"
              inputSize="sm"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Campus LEC"
              required
              autoFocus
            />

            <Input
              id="transformer-capacity"
              label="Transformer capacity"
              inputSize="sm"
              type="number"
              stepper
              value={capacity}
              onChange={(e) => setCapacity(e.target.value)}
              min={0}
              step={50}
              unit="kW"
            />

            <FieldSet className="gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <FieldLegend variant="label" className="mb-0 text-xs font-medium text-(--text-soft)">
                  Member buildings
                </FieldLegend>
                <span className="rounded-[6px] bg-(--surface-subtle) px-2 py-0.5 text-[11px] tabular-nums text-(--text-muted)">
                  {selectedBuildingIds.length} / {buildings.length} selected
                </span>
              </div>
              <div className="relative isolate flex max-h-[180px] flex-col gap-0.5 overflow-y-auto rounded-md border border-(--border-subtle) bg-(--surface-bg) p-1">
                <SlidingHighlight items="[data-lec-building]" className="rounded-[6px] bg-(--surface-hover)" />
                {buildings.length === 0 ? (
                  <EmptyState size="compact" icon={null} title="No buildings available" />
                ) : (
                  buildings.map((building) => {
                    const isSelected = selectedBuildingIds.includes(building.id)
                    return (
                      <FieldLabel
                        key={building.id}
                        data-lec-building=""
                        className={cn(
                          'flex cursor-pointer items-center gap-2.5 rounded-[6px] px-2.5 py-2 transition-colors duration-150',
                          isSelected && 'bg-(--interactive-selected-bg)',
                        )}
                      >
                        <Checkbox
                          checked={isSelected}
                          onCheckedChange={() => toggleBuilding(building.id)}
                          aria-label={building.name}
                        />
                        <Text as="span" size="xs" weight="medium" truncate>{building.name}</Text>
                      </FieldLabel>
                    )
                  })
                )}
              </div>
            </FieldSet>
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={handleClose} disabled={isPending}>
            Cancel
          </Button>
          <Button type="submit" form="create-lec-form" size="sm" loading={isPending} className="min-w-20" aria-live="polite">
            {isPending ? 'Creating…' : 'Create'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
