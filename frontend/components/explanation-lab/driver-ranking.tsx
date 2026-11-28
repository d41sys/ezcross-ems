'use client'

import { useMemo } from 'react'
import type { ExplanationArtifact, ExplanationSelection } from '@/types/explanation-artifact'
import { useExplanationBlocks } from './use-explanation-blocks'
import { BarList, ChartCard, Text } from '@/components/ui'

interface DriverRankingProps {
  selection: ExplanationSelection
  artifact: ExplanationArtifact
  className?: string
}

interface FeatureItem {
  feature: string
  importance: number
}

interface DriverPayload {
  features?: FeatureItem[]
  association_note?: string
}

const BLOCKS = ['driver_ranking']

export function DriverRanking({ selection, artifact, className }: DriverRankingProps) {
  const { blocks, status, retry } = useExplanationBlocks(artifact.id, BLOCKS)
  const payload = blocks.driver_ranking?.inline_payload as DriverPayload | null
  const features = useMemo(() => payload?.features ?? [], [payload?.features])

  return (
    <ChartCard
      title="Top covariate drivers"
      description={
        payload?.association_note ??
        'Absolute Pearson correlation between covariates and target over validation window.'
      }
      actions={
        <Text size="xs" tone="muted">
          {selection.cohort ? 'All hours · not cohort-filtered' : 'Association strength'}
        </Text>
      }
      height="fill"
      className={className}
      loading={status === 'loading'}
      error={status === 'error' ? 'Driver ranking could not be loaded.' : undefined}
      onRetry={retry}
      empty={
        features.length > 0
          ? false
          : blocks.driver_ranking
            ? 'This run used no covariates, so there are no input drivers to rank.'
            : 'Driver ranking was not computed for this explanation — press Recompute.'
      }
    >
      <div className="py-1">
        <BarList
          data={features.slice(0, 8).map((f, i) => ({
            name: f.feature.replace(/_/g, ' '),
            value: Math.abs(f.importance),
            highlighted: i === 0,
          }))}
          max={1}
          valueFormatter={v => v.toFixed(3)}
          variant="rounded"
        />
      </div>
    </ChartCard>
  )
}
