'use client'

import { useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import { Bot, RefreshCw, Sparkles } from '@/components/ui/solar-icons'
import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'
import { createSelection, updateSelection } from '@/lib/explanation-selection'
import { triggerExplanation } from '@/lib/api/experiment-explanations'
import {
  Alert,
  Button,
  ChartCard,
  EmptyState,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { CohortFilter } from './cohort-filter'
import { OptimisationEvidence } from './optimisation-evidence'
import { GuidedToolbar } from './guided-toolbar'
import { LinkedTimeSeries } from './linked-time-series'
import { FeatureTimeHeatmap } from './feature-time-heatmap'
import { DriverRanking } from './driver-ranking'
import { QualityPanel } from './quality-panel'
import { GuidedAnswer } from './guided-answer'
import { EvidencePanel } from './evidence-panel'
import { ExplanationBlocksProvider, useExplanationBlocks } from './use-explanation-blocks'
import { cohortLabel, payloadOf, workloadBlocks, type DriverPayload, type ResidualsPayload } from './evidence'
import { HourlyErrorChart } from './evidence-charts'

interface ExplanationLabProps {
  artifacts: ExplanationArtifact[]
  experimentId: number
  /** Generates the first artifact and refreshes `artifacts` (owned by the result page). */
  onGenerate?: () => Promise<void>
  generating?: boolean
  generationError?: string | null
  /** The list of stored explanations could not be read, so an empty `artifacts` does not mean there are none. */
  loadFailed?: boolean
}

/** Every module in one lab shares a block cache, so each block is requested once. */
export function ExplanationLab(props: ExplanationLabProps) {
  return (
    <ExplanationBlocksProvider>
      <LabContent {...props} />
    </ExplanationBlocksProvider>
  )
}

function LabContent({ artifacts, experimentId, onGenerate, generating, generationError, loadFailed = false }: ExplanationLabProps) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const [selection, setSelection] = useState<ExplanationSelection>(() => createSelection({ mode: 'guided', scope: 'drivers' }))
  const [recomputing, setRecomputing] = useState(false)
  const [recomputeError, setRecomputeError] = useState<string | null>(null)
  const [assistantOpen, setAssistantOpen] = useState(false)

  const readyArtifact = artifacts.find(a => a.status === 'ready')
  const blockIds = workloadBlocks(readyArtifact?.workload)
  const { blocks, status: blocksStatus, retry: retryBlocks } = useExplanationBlocks(readyArtifact?.id, blockIds)
  const blockList = useMemo(() => blockIds.map(id => blocks[id]).filter(b => b != null), [blockIds, blocks])

  /** Recompute = a forced new artifact version from the run's current results. */
  const recompute = async () => {
    if (!token) return
    setRecomputing(true)
    setRecomputeError(null)
    try {
      const result = await triggerExplanation(experimentId, token, true)
      if (result.status === 'failed') {
        setRecomputeError(`Recompute failed: ${result.error ?? 'the explanation job returned no evidence.'}`)
      } else if (onGenerate) {
        await onGenerate()
      } else {
        window.location.reload()
      }
    } catch {
      setRecomputeError('Recompute failed — the explanation service did not respond. Try again.')
    } finally {
      setRecomputing(false)
    }
  }

  if (!readyArtifact) {
    const busy = generating ?? recomputing
    return (
      <EmptyState
        role="status"
        aria-live="polite"
        icon={<Sparkles aria-hidden="true" />}
        title={
          loadFailed
            ? 'The explanations of this run could not be loaded.'
            : artifacts.length === 0 ? 'No explanation data available yet.' : 'Explanation generation is in progress or failed.'
        }
        description={
          generationError || recomputeError ? (
            <Text as="span" tone="danger" role="alert">{generationError ?? recomputeError}</Text>
          ) : loadFailed ? (
            'It may already have one. Reload the page to try again, or generate a new one.'
          ) : undefined
        }
        action={
          <Button type="button" onClick={() => void (onGenerate ? onGenerate() : recompute())} disabled={busy}>
            <Sparkles className="size-4" aria-hidden="true" />
            {busy ? 'Generating explanations…' : 'Generate explanations'}
          </Button>
        }
      />
    )
  }

  const blocksFailed = blocksStatus === 'error'
  const blocksAlert = (
    <Alert
      variant="danger"
      title="Part of the evidence could not be loaded"
      description="What is missing is a loading problem: it does not mean that this run recorded none."
      action={<Button type="button" size="sm" variant="outline" onClick={retryBlocks}>Retry</Button>}
    />
  )
  const isOptimisation = readyArtifact.workload === 'optimisation'
  // A driver block with zero features = the run had no covariates (not missing evidence).
  const noCovariates = blocks.driver_ranking != null && (payloadOf<DriverPayload>(blocks.driver_ranking)?.features?.length ?? 0) === 0
  const setCohort = (cohort: string | null) => setSelection(updateSelection(selection, { cohort }))

  return (
    <div className="flex flex-col gap-4" role="region" aria-label="Explanation lab">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <ToggleGroup
            type="single"
            size="sm"
            value={selection.mode}
            onValueChange={mode => setSelection(updateSelection(selection, { mode: mode as ExplanationSelection['mode'] }))}
            aria-label="Explanation mode"
          >
            <ToggleGroupItem value="guided">Guided</ToggleGroupItem>
            <ToggleGroupItem value="expert">Expert</ToggleGroupItem>
          </ToggleGroup>
          <Text size="xs" tone="muted">
            {selection.mode === 'expert' && isOptimisation ? 'Every solver evidence chart at once: cost terms, limits and the schedule.' : MODE_HINT[selection.mode]}
          </Text>
        </div>
        <div className="flex items-center gap-2">
          <Text size="xs" tone="muted" mono className="mr-1">v{readyArtifact.version}</Text>
          <Button type="button" variant="outline" size="sm" className="gap-1.5" onClick={() => setAssistantOpen(true)}>
            <Bot className="size-3.5" aria-hidden="true" />
            Ask the evidence
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void recompute()}
            disabled={recomputing}
            className="shrink-0 gap-1.5"
            title="Recompute every evidence block from the run's current results"
          >
            <RefreshCw className={cn('size-3.5', recomputing && 'animate-spin')} aria-hidden="true" />
            {recomputing ? 'Recomputing…' : 'Recompute'}
          </Button>
        </div>
      </div>

      {recomputeError && <Alert variant="danger" role="alert" description={recomputeError} />}

      {selection.mode === 'guided' && (
        <>
          <GuidedToolbar selection={selection} onSelectionChange={setSelection} workload={readyArtifact.workload} />
          <GuidedAnswer selection={selection} artifact={readyArtifact} experimentId={experimentId} />
        </>
      )}

      {selection.mode === 'expert' && isOptimisation && <OptimisationEvidence artifact={readyArtifact} experimentId={experimentId} />}

      {selection.mode === 'expert' && !isOptimisation && (
        <>
          {blocksFailed ? blocksAlert : <CohortFilter selected={selection.cohort} onSelect={setCohort} residuals={blocks.residuals} />}
          <LinkedTimeSeries selection={selection} artifact={readyArtifact} />
          {noCovariates && (
            <Alert description="This run used no covariates, so input drivers and hourly association do not apply. Error by hour of day is shown instead." />
          )}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {noCovariates ? (
              <HourlyErrorCard residuals={blocks.residuals} />
            ) : (
              <DriverRanking selection={selection} artifact={readyArtifact} className="h-full" />
            )}
            <QualityPanel
              artifact={readyArtifact}
              units={blocks.residuals?.units}
              residuals={blocks.residuals}
              uncertainty={blocks.uncertainty}
              className="h-full"
            />
          </div>
          {!noCovariates && <FeatureTimeHeatmap selection={selection} artifact={readyArtifact} />}
        </>
      )}

      <Sheet open={assistantOpen} onOpenChange={setAssistantOpen}>
        <SheetContent className="flex w-full flex-col gap-4 overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>Evidence assistant</SheetTitle>
            <SheetDescription>
              Answers are read from this run&apos;s computed evidence (artifact v{readyArtifact.version})
              {selection.mode === 'expert' && selection.cohort ? `, scoped to the ${cohortLabel(selection.cohort)} cohort` : ''}.
            </SheetDescription>
          </SheetHeader>
          {blocksFailed ? blocksAlert : <EvidencePanel selection={selection} artifact={readyArtifact} blocks={blockList} />}
        </SheetContent>
      </Sheet>
    </div>
  )
}

const MODE_HINT: Record<ExplanationSelection['mode'], string> = {
  guided: 'One question at a time, answered with the numbers and the chart behind it.',
  expert: 'Every evidence chart at once, filterable by cohort.',
}

/** Expert card for runs without covariates: where in the day the forecast misses most. */
function HourlyErrorCard({ residuals }: { residuals: ExplanationBlock | null | undefined }) {
  const payload = payloadOf<ResidualsPayload>(residuals)
  const hours = (payload?.by_hour ?? []).filter(h => h.mae > 0)
  const mae = payload?.summary?.mae
  const units = residuals?.units ?? ''
  const worst = [...hours].sort((a, b) => b.mae - a.mae).slice(0, 3).map(h => h.hour)
  return (
    <ChartCard
      title="Error by hour of day"
      description="Mean absolute error per hour; the three worst hours are highlighted."
      actions={<Text variant="eyebrow" size="xs" tone="muted">{units}</Text>}
      height="fill"
      className="h-full"
      empty={hours.length === 0 || mae == null ? 'No per-hour errors were recorded for this run.' : false}
    >
      <HourlyErrorChart byHour={hours} overall={mae ?? 0} units={units} highlight={worst} height={300} />
    </ChartCard>
  )
}
