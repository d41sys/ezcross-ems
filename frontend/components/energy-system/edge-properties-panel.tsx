'use client'

import { X } from '@/components/ui/solar-icons'
import {
  Button,
  Field,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Stack,
  Text,
} from '@/components/ui'
import { getEditorSidePanelClass } from '@/lib/environment-editor-layout'
import { formatDistance } from '@/lib/spatial-utils'
import { cn } from '@/lib/utils'

type CableType = 'overhead' | 'underground' | 'submarine'

interface EdgePropertiesPanelProps {
  edgeId: string
  sourceName: string
  targetName: string
  distance_meters?: number
  cable_type?: CableType
  max_capacity_kw?: number
  onCableTypeChange: (type: CableType) => void
  onMaxCapacityChange: (kw: number) => void
  onDelete: () => void
  onClose: () => void
}

export function EdgePropertiesPanel({
  sourceName,
  targetName,
  distance_meters,
  cable_type = 'overhead',
  max_capacity_kw,
  onCableTypeChange,
  onMaxCapacityChange,
  onDelete,
  onClose,
}: EdgePropertiesPanelProps) {
  return (
    <div className={cn('flex flex-col gap-0 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-right-4 motion-safe:duration-200', getEditorSidePanelClass({ expanded: false }))}>
      <Stack direction="row" gap={3} align="center" justify="between" className="px-3 py-2">
        <Text size="sm" className="font-semibold">
          Connection
        </Text>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close panel" className="rounded-full">
          <X size={14} />
        </Button>
      </Stack>

      <Separator />

      <div className="flex flex-col gap-3 p-3">
        {/* Source → Target */}
        <div className="flex flex-col gap-1">
          <Text size="sm" tone="soft">Route</Text>
          <Text size="sm" className="font-medium truncate">
            {sourceName} → {targetName}
          </Text>
        </div>

        {/* Distance */}
        {distance_meters != null && (
          <Stack direction="row" align="center" gap={3} justify="between">
            <Text size="sm" tone="soft">Distance</Text>
            <Text size="sm" className="text-numeric">
              {formatDistance(distance_meters)}
            </Text>
          </Stack>
        )}

        {/* Cable type */}
        <Field orientation="horizontal" className="gap-3">
          <FieldLabel htmlFor="edge-cable-type" className="whitespace-nowrap">Cable type</FieldLabel>
          <Select value={cable_type} onValueChange={(v) => onCableTypeChange(v as CableType)}>
            <SelectTrigger id="edge-cable-type" className="w-36 shrink-0">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="overhead">Overhead</SelectItem>
              <SelectItem value="underground">Underground</SelectItem>
              <SelectItem value="submarine">Submarine</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        {/* Max capacity */}
        <Field orientation="horizontal" className="gap-3">
          <FieldLabel htmlFor="edge-max-capacity" className="whitespace-nowrap">Max capacity</FieldLabel>
          <Input
            id="edge-max-capacity"
            type="number"
            stepper
            value={max_capacity_kw ?? 0}
            onValueChange={onMaxCapacityChange}
            min={0}
            step={10}
            unit="kW"
            inputSize="sm"
            className="w-36 shrink-0"
          />
        </Field>

        <Separator />

        <Button
          variant="ghost"
          size="sm"
          onClick={onDelete}
          className="w-full justify-center text-(--danger-solid) hover:bg-(--danger-surface)"
        >
          Delete connection
        </Button>
      </div>
    </div>
  )
}
