'use client'

import { GitBranch } from '@/components/ui/solar-icons'
import {
  Badge,
  Card,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import type { Algorithm } from '@/lib/api/experiments'
import type { ForecastModel } from '@/lib/api/models'

interface StepAlgorithmsProps {
  algorithms: Algorithm[]
  value: string[]
  onChange: (ids: string[]) => void
  /** Pre-trained models fetched from /models (empty → fall back to tag-only UI) */
  availableModels?: ForecastModel[]
  /** Current per-algorithm model selection written by the wizard */
  modelSelection?: Record<string, string>
  onModelSelectionChange?: (algorithmId: string, modelId: string | null) => void
  priceFileAttached?: boolean
  /** How many buildings the run has */
  buildingCount?: number
}

export function StepAlgorithms({
  algorithms,
  value,
  onChange,
  availableModels = [],
  modelSelection = {},
  onModelSelectionChange,
  priceFileAttached = true,
  buildingCount = 0,
}: StepAlgorithmsProps) {
  // Group available models by algorithm_id for fast lookup.
  const modelsByAlgo = availableModels.reduce<Record<string, ForecastModel[]>>(
    (acc, model) => {
      const group = acc[model.algorithmId] ?? []
      return { ...acc, [model.algorithmId]: [...group, model] }
    },
    {},
  )

  function toggle(id: string) {
    onChange(value.includes(id) ? value.filter((v) => v !== id) : [...value, id])
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="px-1">
        <Text weight="semibold" className="text-(--text-default)">
          Algorithms
        </Text>
        <Text size="sm" tone="soft" className="mt-0.5">
          Select one or more solver algorithms to compare.
        </Text>
      </div>

      <div className="flex flex-col gap-2">
        {algorithms.map((alg) => {
          const selected = value.includes(alg.id)
          const models = modelsByAlgo[alg.id] ?? []
          const hasModels = models.length > 0
          const selectedModelId = modelSelection[alg.id] ?? (models[0]?.modelId ?? null)

          return (
            <Card
              key={alg.id}
              selectable
              selectionMode="multiple"
              selected={selected}
              onClick={() => toggle(alg.id)}
              className="p-4"
            >
              <div className="flex items-start gap-3">
                <GitBranch className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <Text weight="medium" size="sm" className="text-(--text-default)">
                    {alg.name}
                  </Text>
                  {alg.description && (
                    <Text size="sm" tone="soft" className="mt-0.5">
                      {alg.description}
                    </Text>
                  )}
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {alg.id === 'day_ahead_aggregator' ? (
                      <>
                        <Badge variant="success" size="sm">Bilevel & bill protected</Badge>
                        {priceFileAttached ? (
                          <Badge variant="info" size="sm">Wholesale price CSV: attached</Badge>
                        ) : (
                          <Badge variant="neutral" size="sm">Default wholesale pricing</Badge>
                        )}
                      </>
                    ) : hasModels ? (
                      <Badge variant="info" size="sm">Pre-trained compatible</Badge>
                    ) : null}
                    {alg.maxBuildings == null ? null : buildingCount > alg.maxBuildings ? (
                      <Badge variant="warning" size="sm">
                        Up to {alg.maxBuildings} buildings, {buildingCount} chosen
                      </Badge>
                    ) : (
                      <Badge variant="neutral" size="sm">Up to {alg.maxBuildings} buildings</Badge>
                    )}
                  </div>
                  {hasModels && onModelSelectionChange && (
                    <div
                      className="mt-3 flex items-center gap-2"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Text size="sm" tone="soft" className="shrink-0">
                        Model:
                      </Text>
                      <Select
                        value={selectedModelId ?? undefined}
                        onValueChange={(modelId) => onModelSelectionChange(alg.id, modelId)}
                      >
                        <SelectTrigger
                          aria-label={`Model for ${alg.name}`}
                          className="h-8 max-w-xs text-sm"
                        >
                          <SelectValue placeholder="Select model" />
                        </SelectTrigger>
                        <SelectContent>
                          {models.map((model) => (
                            <SelectItem key={model.modelId} value={model.modelId}>
                              {model.modelId}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  )}
                </div>
              </div>
            </Card>
          )
        })}
      </div>
    </div>
  )
}
