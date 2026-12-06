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
import { createLec, addBuildingToLec, type Building } from '@/lib/api/environments'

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
  const [isPending, setIsPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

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
      const newLec = await createLec(token, envId, {
        name: name.trim(),
        transformer_capacity_kw: parseFloat(capacity) || 500,
      })

      await Promise.all(
        selectedBuildingIds.map((buildingId) => addBuildingToLec(token, newLec.id, buildingId)),
      )

      setName('')
      setCapacity('500')
      setSelectedBuildingIds([])
      onSuccess()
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
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && !isPending && onClose()}>
      <DialogContent className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none sm:max-w-md">
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <Users className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">New energy community</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Group buildings under a shared transformer and local energy tariff.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 px-5 py-4">
          <Form id="create-lec-form" onSubmit={handleSubmit} className="gap-3.5">
            {error && (
              <Alert variant="danger" size="compact">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <Input
              id="lec-name"
              label="Community name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Campus LEC"
              required
              autoFocus
              className="h-8 rounded-[7px] text-xs"
            />

            <Input
              id="transformer-capacity"
              label="Transformer capacity"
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
                <span className="rounded-[5px] bg-(--surface-subtle) px-2 py-0.5 font-mono text-[11px] tabular-nums text-(--text-muted)">
                  {selectedBuildingIds.length} / {buildings.length} selected
                </span>
              </div>
              <div className="relative isolate flex max-h-[180px] flex-col gap-0.5 overflow-y-auto rounded-[9px] border border-(--border-subtle) bg-(--surface-bg) p-1">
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

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={isPending} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button type="submit" form="create-lec-form" size="sm" loading={isPending} className="h-8 min-w-20 rounded-[7px] px-3.5 text-xs" aria-live="polite">
            {isPending ? 'Creating…' : 'Create'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
