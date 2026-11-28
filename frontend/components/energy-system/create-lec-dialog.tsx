'use client'

import { useState } from 'react'
import { Users } from 'lucide-react'
import {
  Alert,
  AlertDescription,
  Dialog,
  DialogBody,
  DialogContent,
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
} from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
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

      for (const buildingId of selectedBuildingIds) {
        await addBuildingToLec(token, newLec.id, buildingId)
      }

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
    <Dialog open={open} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <Form onSubmit={handleSubmit}>
          <DialogHeader>
            <div className="flex items-center gap-2">
              <div className="rounded-token-lg bg-(--interactive-selected-bg) p-2">
                <Users className="h-4 w-4 text-(--accent-text)" />
              </div>
              <DialogTitle className="text-lg">New Energy Community</DialogTitle>
            </div>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-4">
            {error && (
              <Alert variant="danger">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <Input
              id="lec-name"
              label="Community Name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Campus LEC"
              required
            />

            <Input
              id="transformer-capacity"
              label="Transformer Capacity"
              type="number"
              stepper
              value={capacity}
              onChange={(e) => setCapacity(e.target.value)}
              min={0}
              step={50}
              unit="kW"
            />

            <FieldSet className="gap-1.5">
              <FieldLegend variant="label" className="mb-0 flex items-center gap-1.5">
                Member Buildings
                {selectedBuildingIds.length > 0 && (
                  <Text as="span" mono size="sm" tone="soft">
                    ({selectedBuildingIds.length} selected)
                  </Text>
                )}
              </FieldLegend>
              <div className="relative isolate flex max-h-[180px] flex-col gap-0.5 overflow-y-auto rounded-lg border border-(--border-default) p-1">
                <SlidingHighlight items="[data-lec-building]" className="rounded-md bg-(--surface-hover)" />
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
                          'flex cursor-pointer items-center gap-2.5 rounded-md px-3 py-2 transition-colors',
                          isSelected && 'bg-(--interactive-selected-bg)',
                        )}
                      >
                        <Checkbox
                          checked={isSelected}
                          onCheckedChange={() => toggleBuilding(building.id)}
                          aria-label={building.name}
                        />
                        <Text as="span" size="sm" weight="medium" truncate>{building.name}</Text>
                      </FieldLabel>
                    )
                  })
                )}
              </div>
            </FieldSet>
          </DialogBody>

          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={isPending}>
              Cancel
            </Button>
            <Button type="submit" loading={isPending} className="min-w-24" aria-live="polite">
              {isPending ? 'Creating...' : 'Create'}
            </Button>
          </DialogFooter>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
