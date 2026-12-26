'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { Download, LayoutDashboard, Pencil, RefreshCw, Sparkles } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  Link,
  PageHeader,
  Skeleton,
  SkeletonChart,
  Tabs,
  TabsList,
  TabsTrigger,
} from '@/components/ui'
import { ExplanationLab } from '@/components/explanation-lab/explanation-lab'
import { exportExperimentResults } from '@/lib/api/experiments'
import { getForecastTask, runForecastTask, type ForecastTask, type ForecastType } from '@/lib/api/forecast-tasks'
import { formatDateTime, formatDuration } from '@/lib/formatters'
import { ForecastResultsView } from '../forecast-results-view'
import { FORECAST_TYPE_LABELS, FORECAST_UNITS } from '../forecast-options'
import { RunExplanationCard } from './run-explanation-card'
import { RunProgress } from './run-progress'
import { useExperimentRun } from './use-experiment-run'

export interface ForecastRunViewProps {
  runId: number
  /** Owning forecast task: the back link and retry/edit actions point at it. Omit for legacy experiment runs. */
  forecastTaskId?: number
  /** Back target when there is no forecast task. */
  fallbackBack?: { href: string; label: string }
  /** Called with the task name once loaded (e.g. to label the top-bar breadcrumb). */
  onTaskLoaded?: (task: ForecastTask) => void
}

/** One forecast run: live progress while queued/running, the failure and its log, or the results. */
export function ForecastRunView({ runId, forecastTaskId, fallbackBack, onTaskLoaded }: ForecastRunViewProps) {
  const router = useRouter()
  const searchParams = useSearchParams()
  const run = useExperimentRun(runId, forecastTaskId)
  const { experiment, results, token } = run
  const [task, setTask] = useState<ForecastTask | null>(null)
  const [retrying, setRetrying] = useState(false)
  const view = searchParams.get('view') === 'explanation' ? 'explanation' : 'result'

  useEffect(() => {
    if (forecastTaskId == null || !token) return
    let mounted = true
    void getForecastTask(forecastTaskId, token)
      .then((t) => {
        if (!mounted) return
        setTask(t)
        onTaskLoaded?.(t)
      })
      .catch(() => null)
    return () => {
      mounted = false
    }
  }, [forecastTaskId, onTaskLoaded, token])

  const switchView = useCallback(
    (next: string) => {
      const params = new URLSearchParams(searchParams.toString())
      params.set('view', next)
      router.replace(`?${params.toString()}`, { scroll: false })
    },
    [router, searchParams],
  )

  const handleDownload = async () => {
    try {
      const url = URL.createObjectURL(await exportExperimentResults(runId, 'csv', token))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `forecast-run-${runId}.csv`
      anchor.click()
      URL.revokeObjectURL(url)
    } catch {
      run.setError('Download failed. Please try again.')
    }
  }

  const handleRetry = async () => {
    if (forecastTaskId == null) return
    setRetrying(true)
    try {
      const res = await runForecastTask(forecastTaskId, token)
      router.push(`/forecasting/${forecastTaskId}/result/${res.experiment_id}`)
    } catch (err) {
      run.setError(err instanceof Error ? `Retry failed: ${err.message}` : 'Retry failed.')
      setRetrying(false)
    }
  }

  const forecastType = (task?.forecast_type ?? experiment?.forecastType ?? null) as ForecastType | null
  const typeLabel = forecastType ? FORECAST_TYPE_LABELS[forecastType] : null
  const unit = forecastType ? FORECAST_UNITS[forecastType] : 'kW'
  const back =
    forecastTaskId != null
      ? { href: `/forecasting/${forecastTaskId}`, label: task?.name ?? 'Forecast task' }
      : (fallbackBack ?? { href: '/forecasting', label: 'Forecasting' })

  const meta = experiment
    ? [
        typeLabel,
        experiment.algorithmIds.length > 0 ? experiment.algorithmIds.join(', ') : 'Auto model',
        experiment.durationSec != null ? formatDuration(experiment.durationSec) : null,
        `Started ${formatDateTime(experiment.createdAt)}`,
      ]
        .filter(Boolean)
        .join(' · ')
    : undefined

  const completed = experiment?.status === 'completed'
  const failed = experiment?.status === 'failed'

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <Card as="section" className="px-4 py-3.5">
          <PageHeader
            size="sm"
            back={back}
            title={`Run #${runId}`}
            badge={experiment && <Badge status={experiment.status} />}
            description={meta}
            loading={!experiment && !run.error}
            actions={
              completed && results ? (
                <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()}>
                  <Download aria-hidden="true" />
                  Download CSV
                </Button>
              ) : undefined
            }
          />
          {completed && experiment && results && (
            <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
              <Tabs value={view} onValueChange={switchView}>
                <TabsList aria-label="Result views">
                  <TabsTrigger value="result" className="gap-1.5">
                    <LayoutDashboard className="size-4" aria-hidden="true" />
                    Overview
                  </TabsTrigger>
                  <TabsTrigger value="explanation" className="gap-1.5">
                    <Sparkles className="size-4" aria-hidden="true" />
                    Explanation lab
                    {run.explanations.length > 0 && <Badge size="xs">{run.explanations.length}</Badge>}
                  </TabsTrigger>
                </TabsList>
              </Tabs>
            </div>
          )}
        </Card>

        {run.error && <Alert variant="danger" description={run.error} />}

        {run.resultsError && (
          <Alert
            variant="danger"
            title="Could not load full results"
            description={run.resultsError}
            action={
              <Button type="button" variant="outline" size="sm" onClick={run.retryResults}>
                <RefreshCw aria-hidden="true" />
                Retry
              </Button>
            }
          />
        )}

        {!experiment && !run.error && (
          <div className="flex flex-col gap-3" aria-busy="true">
            <Skeleton className="h-40 w-full" />
            <SkeletonChart />
          </div>
        )}

        {experiment && !completed && (
          <RunProgress
            experiment={experiment}
            failureActions={
              failed && forecastTaskId != null ? (
                <div className="flex flex-wrap gap-2">
                  <Button type="button" size="sm" onClick={() => void handleRetry()} loading={retrying}>
                    <RefreshCw aria-hidden="true" />
                    Retry run
                  </Button>
                  <Button asChild variant="outline" size="sm">
                    <Link href={`/forecasting/${forecastTaskId}`} animation="none">
                      <Pencil aria-hidden="true" />
                      Edit task
                    </Link>
                  </Button>
                </div>
              ) : undefined
            }
          />
        )}

        {completed && !results && (
          <Alert
            variant="info"
            title="Results are still being finalized."
            description="The run is complete, but its result payload is not available yet."
            action={
              <Button type="button" variant="outline" size="sm" onClick={() => void run.reload()} disabled={run.reloading}>
                <RefreshCw aria-hidden="true" />
                {run.reloading ? 'Reloading…' : 'Reload result'}
              </Button>
            }
          />
        )}

        {completed && experiment && results && (
          view === 'result' ? (
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_22rem] xl:items-start">
              <ForecastResultsView experiment={experiment} results={results} drift={run.drift} driftFailed={run.driftFailed} unit={unit} />
              <RunExplanationCard
                experimentId={experiment.id}
                token={token}
                unit={unit}
                onArtifactsUpdated={run.setExplanations}
                onOpenLab={() => switchView('explanation')}
                className="xl:sticky xl:top-3"
              />
            </div>
          ) : (
            <div role="tabpanel" aria-label="Explanation lab">
              <ExplanationLab
                artifacts={run.explanations}
                experimentId={experiment.id}
                onGenerate={run.generateExplanations}
                generating={run.generatingExplanation}
                generationError={run.explanationError}
                loadFailed={run.explanationsFailed}
              />
            </div>
          )
        )}
      </div>
    </div>
  )
}
