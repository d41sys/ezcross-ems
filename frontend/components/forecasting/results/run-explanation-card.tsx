'use client'

import { useCallback, useEffect, useState } from 'react'
import { ArrowUpRight, BarChart3, RefreshCw, ShieldCheck, Sparkles } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Separator,
  Spinner,
  Text,
  type BadgeVariant,
} from '@/components/ui'
import {
  getExplanationBlock,
  listExplanations,
  triggerExplanation,
} from '@/lib/api/experiment-explanations'
import { ApiError } from '@/lib/api/core'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'

export interface RunExplanationCardProps {
  experimentId: number
  token: string
  /** Target unit (e.g. kW, kWh, EUR/MWh) used when formatting error metrics. */
  unit?: string
  /** Optional callback invoked whenever stored artifacts are loaded or updated. */
  onArtifactsUpdated?: (artifacts: ExplanationArtifact[]) => void
  /** Optional callback to open the full interactive Explanation Lab tab. */
  onOpenLab?: () => void
  className?: string
}

interface DriverFeature {
  feature: string
  importance: number
}

interface DriverRankingPayload {
  features?: DriverFeature[]
  association_note?: string
}

interface ResidualsSummaryPayload {
  series?: Array<Record<string, unknown>>
  summary?: {
    mae?: number
    rmse?: number
    mean_error?: number
    max_abs_error?: number
  }
}

interface UncertaintySummaryPayload {
  summary?: {
    mean_interval_width?: number | null
    coverage_p10_p90?: number | null
  }
}

interface EvidenceBlocksState {
  driverRanking: ExplanationBlock | null
  residuals: ExplanationBlock | null
  uncertainty: ExplanationBlock | null
  /** What could not be read. A block that was never computed (404) is absent, not failed. */
  failed: string[]
}

const EMPTY_BLOCKS: EvidenceBlocksState = {
  driverRanking: null,
  residuals: null,
  uncertainty: null,
  failed: [],
}

const isLoadFailure = (result: PromiseSettledResult<ExplanationBlock>) =>
  result.status === 'rejected' && !(result.reason instanceof ApiError && result.reason.status === 404)

const DRIVERS = 'feature drivers'

const QUALITY_LABELS: Record<string, string> = {
  mae: 'MAE',
  rmse: 'RMSE',
  coverage_p10_p90: 'P10–P90 coverage',
  objective_reconstruction: 'Objective drift',
}

function artifactStatusVariant(status: ExplanationArtifact['status']): BadgeVariant {
  switch (status) {
    case 'ready':
      return 'success'
    case 'failed':
      return 'danger'
    case 'queued':
    case 'computing':
      return 'info'
    case 'partial':
      return 'warning'
    default:
      return 'neutral'
  }
}

function artifactStatusLabel(status: ExplanationArtifact['status']): string {
  switch (status) {
    case 'ready':
      return 'Ready'
    case 'failed':
      return 'Failed'
    case 'queued':
      return 'Queued'
    case 'computing':
      return 'Computing'
    case 'partial':
      return 'Partial'
    case 'cancelled':
      return 'Cancelled'
    default:
      return status
  }
}

function humanizeLabel(value: string): string {
  return value
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase())
}

function formatMetricValue(key: string, value: number, unit: string): string {
  if (key === 'coverage_p10_p90') {
    return `${formatNumber(value * 100, 1)}%`
  }
  if (key === 'objective_reconstruction') {
    return `€${formatNumber(value, 4)}`
  }
  const formatted = formatNumber(value, Math.abs(value) >= 100 ? 1 : 2)
  return unit ? `${formatted} ${unit}` : formatted
}

function extractDriverPayload(block: ExplanationBlock | null): DriverRankingPayload | null {
  return (block?.inline_payload as DriverRankingPayload | null | undefined) ?? null
}

function extractResidualsPayload(block: ExplanationBlock | null): ResidualsSummaryPayload | null {
  return (block?.inline_payload as ResidualsSummaryPayload | null | undefined) ?? null
}

function extractUncertaintyPayload(block: ExplanationBlock | null): UncertaintySummaryPayload | null {
  return (block?.inline_payload as UncertaintySummaryPayload | null | undefined) ?? null
}

/**
 * Compact, self-contained explanation summary shown next to a run's results in the workbench.
 * Loads stored explanation artifacts & evidence blocks via the API client, and lets users
 * generate or refresh explanations without leaving the result view.
 */
export function RunExplanationCard({
  experimentId,
  token,
  unit = 'kW',
  onArtifactsUpdated,
  onOpenLab,
  className,
}: RunExplanationCardProps) {
  const [artifacts, setArtifacts] = useState<ExplanationArtifact[]>([])
  const [loadedKey, setLoadedKey] = useState<string | null>(null)
  const [blocks, setBlocks] = useState<EvidenceBlocksState>(EMPTY_BLOCKS)
  const [loadedBlocksKey, setLoadedBlocksKey] = useState<string | null>(null)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  /** The stored explanations could not be read, so an empty list does not mean there are none. */
  const [listFailed, setListFailed] = useState(false)

  const fetchKey = token ? `${experimentId}:${token}` : null
  const loadingArtifacts = fetchKey !== null && loadedKey !== fetchKey

  const readyArtifact = artifacts.find((artifact) => artifact.status === 'ready') ?? null
  const latestArtifact = artifacts[0] ?? null
  const readyArtifactId = readyArtifact?.id ?? null
  const readyArtifactWorkload = readyArtifact?.workload ?? null

  const blocksKey =
    readyArtifactId != null && token && readyArtifactWorkload !== 'optimisation'
      ? `${readyArtifactId}:${token}`
      : null
  const loadingBlocks = blocksKey !== null && loadedBlocksKey !== blocksKey
  const activeBlocks = blocksKey !== null && loadedBlocksKey === blocksKey ? blocks : EMPTY_BLOCKS

  const loadArtifacts = useCallback(
    async (options?: { clearError?: boolean }): Promise<ExplanationArtifact[] | null> => {
      if (!token || !fetchKey) return null
      const clearError = options?.clearError ?? true
      if (clearError) {
        setError(null)
      }
      try {
        const loaded = await listExplanations(experimentId, token)
        setListFailed(false)
        setArtifacts(loaded)
        setLoadedKey(fetchKey)
        onArtifactsUpdated?.(loaded)
        return loaded
      } catch (err) {
        setListFailed(true)
        if (clearError) {
          setError(
            err instanceof Error && err.message
              ? `Could not load stored explanation: ${err.message}`
              : 'Could not load stored explanation for this run.',
          )
        }
        setLoadedKey(fetchKey)
        return null
      }
    },
    [experimentId, fetchKey, onArtifactsUpdated, token],
  )

  useEffect(() => {
    if (!fetchKey || !token) return
    let active = true
    void listExplanations(experimentId, token)
      .then((loaded) => {
        if (!active) return
        setError(null)
        setListFailed(false)
        setArtifacts(loaded)
        onArtifactsUpdated?.(loaded)
      })
      .catch((err) => {
        if (!active) return
        setListFailed(true)
        setError(
          err instanceof Error && err.message
            ? `Could not load stored explanation: ${err.message}`
            : 'Could not load stored explanation for this run.',
        )
      })
      .finally(() => {
        if (active) setLoadedKey(fetchKey)
      })

    return () => {
      active = false
    }
  }, [experimentId, fetchKey, onArtifactsUpdated, token])

  useEffect(() => {
    if (!blocksKey || readyArtifactId == null || !token) return
    let active = true
    void Promise.allSettled([
      getExplanationBlock(readyArtifactId, 'driver_ranking', token),
      getExplanationBlock(readyArtifactId, 'residuals', token),
      getExplanationBlock(readyArtifactId, 'uncertainty', token),
    ])
      .then(([driverRes, residualsRes, uncertaintyRes]) => {
        if (!active) return
        setBlocks({
          driverRanking: driverRes.status === 'fulfilled' ? driverRes.value : null,
          residuals: residualsRes.status === 'fulfilled' ? residualsRes.value : null,
          uncertainty: uncertaintyRes.status === 'fulfilled' ? uncertaintyRes.value : null,
          failed: [
            isLoadFailure(driverRes) ? DRIVERS : null,
            isLoadFailure(residualsRes) ? 'validation steps' : null,
            isLoadFailure(uncertaintyRes) ? 'band width' : null,
          ].filter((name) => name !== null),
        })
      })
      .finally(() => {
        if (active) setLoadedBlocksKey(blocksKey)
      })

    return () => {
      active = false
    }
  }, [blocksKey, readyArtifactId, token])

  const handleGenerate = async (force: boolean) => {
    if (!token) return
    setGenerating(true)
    setError(null)
    try {
      const triggered = await triggerExplanation(experimentId, token, force)
      if (triggered.status === 'failed') {
        setError(
          triggered.error
            ? `Explanation generation failed: ${triggered.error}`
            : 'Explanation generation failed. Please try again.',
        )
        await loadArtifacts({ clearError: false })
        return
      }
      await loadArtifacts()
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? `Explanation generation failed: ${err.message}`
          : 'Explanation generation failed. Please try again.',
      )
    } finally {
      setGenerating(false)
    }
  }

  const driverPayload = extractDriverPayload(activeBlocks.driverRanking)
  const residualsPayload = extractResidualsPayload(activeBlocks.residuals)
  const uncertaintyPayload = extractUncertaintyPayload(activeBlocks.uncertainty)
  const topFeatures = (driverPayload?.features ?? []).slice(0, 5)
  const resolvedUnit = activeBlocks.residuals?.units || unit

  const qualityEntries = Object.entries(readyArtifact?.quality_summary ?? {})
  const validationSteps = residualsPayload?.series?.length ?? null
  const meanBandWidth = uncertaintyPayload?.summary?.mean_interval_width ?? null

  return (
    <Card as="section" className={cn('flex flex-col', className)}>
      <CardHeader className="pb-3">
        <div className="flex flex-col gap-1.5">
          <CardTitle className="flex items-center gap-2">
            <Sparkles className="size-4 text-(--text-soft)" aria-hidden="true" />
            Run explanation
          </CardTitle>
          <CardDescription className="text-[13px]">
            {readyArtifact
              ? `Stored with Run #${experimentId} · ${readyArtifact.target}`
              : `Evidence attached to Run #${experimentId}`}
          </CardDescription>
          {readyArtifact && (
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <Badge variant={artifactStatusVariant(readyArtifact.status)} size="sm" dot>
                {artifactStatusLabel(readyArtifact.status)}
              </Badge>
              <Badge variant="market_price" size="sm">
                {humanizeLabel(readyArtifact.provider)}
              </Badge>
              <Badge variant="outline" size="sm" className="tabular-nums">
                v{readyArtifact.version}
              </Badge>
            </div>
          )}
          {!readyArtifact && latestArtifact && (
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <Badge variant={artifactStatusVariant(latestArtifact.status)} size="sm" dot>
                {artifactStatusLabel(latestArtifact.status)}
              </Badge>
              <Badge variant="outline" size="sm" className="tabular-nums">
                v{latestArtifact.version}
              </Badge>
            </div>
          )}
        </div>
        {readyArtifact && (
          <CardAction>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void handleGenerate(true)}
              disabled={generating || loadingArtifacts}
              aria-label="Refresh explanation"
            >
              <RefreshCw
                className={cn('size-3.5', generating && 'animate-spin')}
                aria-hidden="true"
              />
              {generating ? 'Refreshing…' : 'Refresh'}
            </Button>
          </CardAction>
        )}
      </CardHeader>

      <CardContent className="flex flex-col gap-3">
        {error && (
          <Alert
            variant="danger"
            size="compact"
            title="Explanation unavailable"
            description={error}
          />
        )}

        {loadingArtifacts ? (
          <div
            className="flex items-center gap-2 py-4"
            role="status"
            aria-label="Loading explanation"
          >
            <Spinner size="sm" ariaLabel="Loading explanation" />
            <Text size="sm" tone="muted">
              Loading stored explanation…
            </Text>
          </div>
        ) : !readyArtifact ? (
          <div className="flex flex-col gap-3 border border-dashed border-(--border-default) p-3.5">
            {latestArtifact?.status === 'failed' && latestArtifact.error && !error && (
              <Alert
                variant="danger"
                size="compact"
                title="Last explanation attempt failed"
                description={latestArtifact.error}
              />
            )}
            <Text size="sm" tone="soft">
              {listFailed
                ? 'This run may already have an explanation. Reload the page to try again, or generate a new one.'
                : latestArtifact?.status === 'failed'
                ? 'Re-run explanation generation to compute and store evidence blocks for this run.'
                : 'No stored explanation artifact exists for this run yet. Generate one to inspect feature drivers and validation quality.'}
            </Text>
            <div>
              <Button
                type="button"
                size="sm"
                onClick={() => void handleGenerate(false)}
                loading={generating}
                disabled={generating}
              >
                <Sparkles className="size-3.5" aria-hidden="true" />
                {generating ? 'Generating explanation…' : 'Generate explanation'}
              </Button>
            </div>
          </div>
        ) : (
          <>
            {activeBlocks.failed.length > 0 && (
              <Alert
                variant="danger"
                size="compact"
                title="Part of the evidence could not be loaded"
                description={`Missing here: ${activeBlocks.failed.join(', ')}. Reload the page to try again.`}
              />
            )}
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <Text
                  as="h4"
                  size="xs"
                  weight="medium"
                  tone="muted"
                  className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider"
                >
                  <BarChart3 className="size-3.5" aria-hidden="true" />
                  Top feature drivers
                </Text>
                {topFeatures.length > 0 && (
                  <Text as="span" variant="numeric" size="xs" tone="muted" className="text-[11px]">
                    {topFeatures.length} driver{topFeatures.length === 1 ? '' : 's'}
                  </Text>
                )}
              </div>

              {loadingBlocks ? (
                <div className="flex items-center gap-2 py-2" role="status">
                  <Spinner size="xs" ariaLabel="Loading feature drivers" />
                  <Text size="xs" tone="muted">
                    Loading evidence blocks…
                  </Text>
                </div>
              ) : topFeatures.length > 0 ? (
                <ul className="flex flex-col gap-2" aria-label="Feature driver contributions">
                  {topFeatures.map((item) => {
                    const magnitude = Math.min(Math.max(Math.abs(item.importance), 0), 1)
                    const barWidthPct = Math.round(magnitude * 100)
                    return (
                      <li key={item.feature} className="flex flex-col gap-1">
                        <div className="flex items-baseline justify-between gap-2">
                          <Text as="span" size="sm" tone="default" truncate className="text-[13px]">
                            {humanizeLabel(item.feature)}
                          </Text>
                          <Text
                            as="span"
                            variant="numeric"
                            size="sm"
                            weight="medium"
                            tone="default"
                            className="shrink-0 text-[13px] tabular-nums"
                          >
                            {formatNumber(item.importance, 3)}
                          </Text>
                        </div>
                        <div
                          className="h-1.5 w-full overflow-hidden rounded-full bg-(--surface-subtle)"
                          aria-hidden="true"
                        >
                          <div
                            className="h-full rounded-full bg-(--interactive-primary-bg)"
                            style={{ width: `${barWidthPct}%` }}
                          />
                        </div>
                      </li>
                    )
                  })}
                </ul>
              ) : (
                <Text size="xs" tone="muted" className="text-[11px]">
                  {activeBlocks.failed.includes(DRIVERS)
                    ? 'Not loaded.'
                    : driverPayload?.association_note ?? 'No covariate driver contributions recorded for this run.'}
                </Text>
              )}

              {topFeatures.length > 0 && driverPayload?.association_note && (
                <Text size="xs" tone="muted" className="text-[11px]">
                  {driverPayload.association_note}
                </Text>
              )}
            </div>

            <Separator />

            <div className="flex flex-col gap-2">
              <Text
                as="h4"
                size="xs"
                weight="medium"
                tone="muted"
                className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider"
              >
                <ShieldCheck className="size-3.5" aria-hidden="true" />
                Quality &amp; grounding
              </Text>

              {qualityEntries.length > 0 || validationSteps != null || meanBandWidth != null ? (
                <dl className="flex flex-col gap-1.5">
                  {qualityEntries.map(([key, metric]) => (
                    <div
                      key={key}
                      className="flex items-baseline justify-between gap-2 border-b border-dashed border-(--border-subtle) pb-1.5"
                    >
                      <Text as="dt" size="xs" tone="muted" className="text-[11px]">
                        {QUALITY_LABELS[key] ?? humanizeLabel(key)}
                      </Text>
                      <Text
                        as="dd"
                        variant="numeric"
                        size="sm"
                        weight="medium"
                        tone="default"
                        className="text-[13px] tabular-nums"
                      >
                        {formatMetricValue(key, metric.value, resolvedUnit)}
                      </Text>
                    </div>
                  ))}
                  {meanBandWidth != null && (
                    <div className="flex items-baseline justify-between gap-2 border-b border-dashed border-(--border-subtle) pb-1.5">
                      <Text as="dt" size="xs" tone="muted" className="text-[11px]">
                        Mean P10–P90 width
                      </Text>
                      <Text
                        as="dd"
                        variant="numeric"
                        size="sm"
                        weight="medium"
                        tone="default"
                        className="text-[13px] tabular-nums"
                      >
                        {formatMetricValue('width', meanBandWidth, resolvedUnit)}
                      </Text>
                    </div>
                  )}
                  {validationSteps != null && (
                    <div className="flex items-baseline justify-between gap-2 pb-0.5">
                      <Text as="dt" size="xs" tone="muted" className="text-[11px]">
                        Validation steps
                      </Text>
                      <Text
                        as="dd"
                        variant="numeric"
                        size="sm"
                        weight="medium"
                        tone="default"
                        className="text-[13px] tabular-nums"
                      >
                        {formatNumber(validationSteps, 0)}
                      </Text>
                    </div>
                  )}
                </dl>
              ) : (
                <Text size="xs" tone="muted" className="text-[11px]">
                  No validation quality metrics recorded on this artifact.
                </Text>
              )}

              <Text size="xs" tone="muted" className="text-[11px]">
                {readyArtifact.workload === 'optimisation'
                  ? 'Grounded in stored solver decomposition blocks.'
                  : 'Grounded in stored validation evidence · non-causal association.'}
              </Text>
            </div>

            {onOpenLab && (
              <>
                <Separator />
                <div className="flex justify-end">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={onOpenLab}
                    className="gap-1.5"
                  >
                    Open explanation lab
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </Button>
                </div>
              </>
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}
