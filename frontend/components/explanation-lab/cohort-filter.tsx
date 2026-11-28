'use client'

import { useId, useMemo } from 'react'
import { Text, ToggleGroup, ToggleGroupItem } from '@/components/ui'
import type { ExplanationBlock } from '@/types/explanation-artifact'
import { cohortAvailability, formatQuantity, highErrorThreshold, payloadOf, type ResidualsPayload } from './evidence'

interface CohortFilterProps {
  selected: string | null
  onSelect: (cohort: string | null) => void
  residuals?: ExplanationBlock | null
}

const ALL = 'all'

/**
 * Inline cohort filter for the expert workspace: a segmented control whose counts are the real
 * number of validation hours per cohort. A cohort with no hours (or no calendar dates to classify
 * them) is disabled, and the reason is written under the control instead of hidden in a tooltip.
 */
export function CohortFilter({ selected, onSelect, residuals }: CohortFilterProps) {
  const payload = payloadOf<ResidualsPayload>(residuals)
  const series = useMemo(() => payload?.series ?? [], [payload?.series])
  const mae = payload?.summary?.mae
  const cohorts = useMemo(() => cohortAvailability(series, mae), [series, mae])
  const threshold = highErrorThreshold(mae)
  const uid = useId()
  const unavailable = cohorts.filter(c => c.unavailable != null && c.id !== selected)

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-3">
        <Text variant="eyebrow" tone="muted">Cohort</Text>
        <ToggleGroup
          type="single"
          size="sm"
          value={selected ?? ALL}
          onValueChange={v => onSelect(v === ALL ? null : v)}
          aria-label="Cohort filter"
          className="flex-wrap"
        >
          <ToggleGroupItem value={ALL}>
            All hours <Text as="span" mono size="xs" tone="muted">{series.length}</Text>
          </ToggleGroupItem>
          {cohorts.map(c => (
            <ToggleGroupItem
              key={c.id}
              value={c.id}
              disabled={c.unavailable != null && c.id !== selected}
              aria-describedby={c.unavailable != null ? `${uid}-${c.id}` : undefined}
            >
              {c.label} <Text as="span" mono size="xs" tone="muted">{c.count}</Text>
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-0.5">
        {threshold != null && (
          <Text size="xs" tone="muted">High error = misses above {formatQuantity(threshold, residuals?.units)} (1.5× MAE)</Text>
        )}
        {unavailable.map(c => (
          <Text key={c.id} id={`${uid}-${c.id}`} size="xs" tone="muted">
            {c.label}: {c.unavailable}
          </Text>
        ))}
      </div>
    </div>
  )
}
