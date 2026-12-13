'use client'

import { useCallback, useEffect, useState } from 'react'
import NextLink from 'next/link'
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  History,
  Play,
  RefreshCw,
  RotateCcw,
  Settings2,
  ShieldCheck,
  TrendingUp,
  Trophy,
} from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Collapse,
  EmptyState,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Timeline,
  toast,
  type TimelineItem,
} from '@/components/ui'
import {
  evaluateChallengers,
  getTaskLeaderboard,
  promoteCandidate,
  updateChampionPolicy,
  type ChampionMetric,
  type LeaderboardEntry,
  type PromotionEvent,
  type PromotionTrigger,
  type TaskLeaderboardResponse,
} from '@/lib/api/champion-challenger'
import { cn } from '@/lib/utils'
import { modelLabel } from './forecast-options'

const METRIC_OPTIONS: { value: ChampionMetric; label: string; direction: string }[] = [
  { value: 'smape', label: 'sMAPE (%)', direction: 'Lower is better' },
  { value: 'mae', label: 'MAE', direction: 'Lower is better' },
  { value: 'rmse', label: 'RMSE', direction: 'Lower is better' },
  { value: 'pinball', label: 'Pinball / WQL', direction: 'Lower is better' },
  { value: 'crps', label: 'CRPS', direction: 'Lower is better' },
  { value: 'r2', label: 'R²', direction: 'Higher is better' },
]

const METRIC_LABELS: Record<ChampionMetric, string> = {
  smape: 'sMAPE',
  mae: 'MAE',
  rmse: 'RMSE',
  pinball: 'Pinball',
  crps: 'CRPS',
  r2: 'R²',
}

const TRIGGER_LABELS: Record<PromotionTrigger, string> = {
  auto_evaluate: 'Auto-evaluate',
  manual_promote: 'Manual promote',
  rollback: 'Rollback',
  scheduled_retrain: 'Scheduled retrain',
}

function formatMetricVal(value: number | null | undefined, metric?: ChampionMetric): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  const digits = abs >= 1000 ? 0 : abs >= 100 ? 1 : abs >= 1 ? 2 : 3
  const formatted = value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return metric === 'smape' ? `${formatted}%` : formatted
}

function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return 'Never'
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso
  return parsed.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatDelta(
  delta: number | null,
  improvementPct: number | null,
  higherIsBetter: boolean,
): { label: string; positive: boolean } {
  if (delta === null || improvementPct === null) {
    return { label: '—', positive: false }
  }
  const sign = delta > 0 ? '+' : ''
  const pctSign = improvementPct > 0 ? '+' : ''
  const better = higherIsBetter ? delta > 0 : delta < 0
  return {
    label: `${sign}${formatMetricVal(delta)} (${pctSign}${improvementPct.toFixed(2)}%)`,
    positive: better,
  }
}

export interface ChampionLeaderboardPanelProps {
  taskId: number
  token: string
  /** Compact mode hides the standalone full-page CTA header when embedded inside `/forecasting/[taskId]`. */
  compact?: boolean
}

export function ChampionLeaderboardPanel({
  taskId,
  token,
  compact = false,
}: ChampionLeaderboardPanelProps) {
  const [data, setData] = useState<TaskLeaderboardResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [policyOpen, setPolicyOpen] = useState(!compact)
  const [primaryMetric, setPrimaryMetric] = useState<ChampionMetric>('smape')
  const [minImprovementPct, setMinImprovementPct] = useState('2.0')
  const [autoPromoteEnabled, setAutoPromoteEnabled] = useState(true)
  const [retrainCron, setRetrainCron] = useState('')

  const [savingPolicy, setSavingPolicy] = useState(false)
  const [evaluating, setEvaluating] = useState(false)
  const [promotingKey, setPromotingKey] = useState<string | null>(null)
  const [evaluationNote, setEvaluationNote] = useState<{
    promoted: boolean
    reason: string
  } | null>(null)

  const syncPolicyForm = useCallback((resp: TaskLeaderboardResponse) => {
    setPrimaryMetric(resp.policy.primary_metric)
    setMinImprovementPct(String(resp.policy.min_improvement_pct))
    setAutoPromoteEnabled(resp.policy.auto_promote_enabled)
    setRetrainCron(resp.policy.retrain_cron ?? '')
  }, [])

  const refreshLeaderboard = useCallback(async () => {
    if (!token || !taskId) return
    setLoading(true)
    setError(null)
    try {
      const resp = await getTaskLeaderboard(taskId, token)
      setData(resp)
      syncPolicyForm(resp)
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Failed to load champion leaderboard.',
      )
    } finally {
      setLoading(false)
    }
  }, [taskId, token, syncPolicyForm])

  useEffect(() => {
    if (!token || !taskId) return
    let cancelled = false
    getTaskLeaderboard(taskId, token)
      .then((resp) => {
        if (cancelled) return
        setData(resp)
        setError(null)
        syncPolicyForm(resp)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : 'Failed to load champion leaderboard.',
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [taskId, token, syncPolicyForm])

  async function handleSavePolicy() {
    const parsedMin = Number(minImprovementPct)
    if (!Number.isFinite(parsedMin) || parsedMin < 0 || parsedMin > 100) {
      toast.error('Minimum improvement % must be between 0 and 100.')
      return
    }
    setSavingPolicy(true)
    try {
      await updateChampionPolicy(
        taskId,
        {
          primary_metric: primaryMetric,
          min_improvement_pct: parsedMin,
          auto_promote_enabled: autoPromoteEnabled,
          retrain_cron: retrainCron.trim() || null,
        },
        token,
      )
      const refreshed = await getTaskLeaderboard(taskId, token)
      setData(refreshed)
      syncPolicyForm(refreshed)
      toast.success('Champion promotion policy saved.')
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : 'Could not save champion policy.',
      )
    } finally {
      setSavingPolicy(false)
    }
  }

  async function handleEvaluateChallengers() {
    setEvaluating(true)
    try {
      const res = await evaluateChallengers(taskId, token)
      setData(res.leaderboard)
      syncPolicyForm(res.leaderboard)
      setEvaluationNote({ promoted: res.promoted, reason: res.reason })
      if (res.promoted) {
        toast.success(`New champion promoted: ${res.promotion_event?.new_algorithm ?? 'model'}`)
      } else {
        toast.info(res.reason)
      }
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : 'Challenger evaluation failed.',
      )
    } finally {
      setEvaluating(false)
    }
  }

  async function handleManualPromote(
    entry: LeaderboardEntry,
    trigger: 'manual_promote' | 'rollback' = 'manual_promote',
  ) {
    const key = `${entry.experiment_id}:${entry.algorithm}`
    setPromotingKey(key)
    try {
      const reason =
        trigger === 'rollback'
          ? `Rolled back champion to ${entry.algorithm} (experiment #${entry.experiment_id})`
          : `Manually promoted ${entry.algorithm} (experiment #${entry.experiment_id})`
      const res = await promoteCandidate(
        taskId,
        {
          experiment_id: entry.experiment_id,
          algorithm: entry.algorithm,
          reason,
          trigger,
        },
        token,
      )
      setData(res.leaderboard)
      syncPolicyForm(res.leaderboard)
      setEvaluationNote({ promoted: res.promoted, reason: res.reason })
      toast.success(
        trigger === 'rollback'
          ? `Rolled back champion to ${entry.algorithm}.`
          : `Promoted ${entry.algorithm} to champion.`,
      )
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Promotion failed.')
    } finally {
      setPromotingKey(null)
    }
  }

  if (loading && !data) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center gap-3 py-10">
          <Spinner size="sm" ariaLabel="Loading champion leaderboard" />
          <Text size="sm" tone="muted">
            Loading champion/challenger leaderboard…
          </Text>
        </CardContent>
      </Card>
    )
  }

  if (error && !data) {
    return (
      <Alert variant="danger">
        <AlertTitle>Leaderboard unavailable</AlertTitle>
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    )
  }

  if (!data) return null

  const { policy, leaderboard, promotion_history: history, higher_is_better } = data
  const primaryLabel = METRIC_LABELS[policy.primary_metric]

  const priorChampionKeys = new Set(
    history
      .filter((ev) => ev.previous_experiment_id && ev.previous_algorithm)
      .map((ev) => `${ev.previous_experiment_id}:${ev.previous_algorithm}`),
  )

  const timelineItems: TimelineItem[] = history.map((ev: PromotionEvent) => {
    const isRollback = ev.trigger === 'rollback'
    const metricLabel = METRIC_LABELS[ev.metric_name] ?? ev.metric_name
    const transition = ev.previous_algorithm
      ? `${modelLabel(ev.previous_algorithm)} → ${modelLabel(ev.new_algorithm)}`
      : `Initial champion: ${modelLabel(ev.new_algorithm)}`
    return {
      label: transition,
      time: formatTimestamp(ev.created_at),
      state: isRollback ? 'warning' : 'success',
      description: ev.reason,
      content: (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <Badge variant={isRollback ? 'warning' : 'brand'} size="xs">
            {TRIGGER_LABELS[ev.trigger] ?? ev.trigger}
          </Badge>
          <Badge variant="neutral" size="xs" className="tabular-nums">
            {metricLabel}: {formatMetricVal(ev.new_metric_value, ev.metric_name)}
          </Badge>
          {ev.improvement_pct !== null && (
            <Badge
              variant={ev.improvement_pct > 0 ? 'success' : 'neutral'}
              size="xs"
              className="tabular-nums"
            >
              {ev.improvement_pct > 0 ? '+' : ''}
              {ev.improvement_pct.toFixed(2)}%
            </Badge>
          )}
          {ev.new_experiment_id !== null && (
            <Link
              href={`/experiments/${ev.new_experiment_id}/results`}
              className="inline-flex items-center gap-1 text-xs text-(--accent-text)"
            >
              Run #{ev.new_experiment_id}
              <ExternalLink className="size-3" aria-hidden="true" />
            </Link>
          )}
        </div>
      ),
    }
  })

  return (
    <Stack gap={4}>
      {/* ── Current Champion Banner Card ───────────────────────────────────── */}
      <Card as="section" aria-label="Current champion">
        <CardHeader
          action={
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                variant={policy.auto_promote_enabled ? 'success' : 'neutral'}
                size="sm"
              >
                <ShieldCheck className="size-3.5" aria-hidden="true" />
                {policy.auto_promote_enabled ? 'Auto-promote ON' : 'Auto-promote OFF'}
              </Badge>
              {compact && (
                <Button asChild variant="outline" size="sm">
                  <NextLink href={`/dashboard/forecasting-leaderboard?taskId=${taskId}`}>
                    Full leaderboard
                    <ArrowRight className="size-3.5" aria-hidden="true" />
                  </NextLink>
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPolicyOpen((prev) => !prev)}
              >
                <Settings2 className="size-3.5" aria-hidden="true" />
                {policyOpen ? 'Hide policy' : 'Policy'}
              </Button>
              <Button
                variant="default"
                size="sm"
                onClick={() => void handleEvaluateChallengers()}
                disabled={evaluating}
              >
                {evaluating ? (
                  <Spinner size="xs" ariaLabel="Evaluating challengers" />
                ) : (
                  <Play className="size-3.5" aria-hidden="true" />
                )}
                Evaluate Challengers Now
              </Button>
            </div>
          }
        >
          <div className="flex items-center gap-2">
            <Trophy className="size-4 text-(--accent-text)" aria-hidden="true" />
            <CardTitle>Champion Model &amp; Promotion Status</CardTitle>
          </div>
          <CardDescription>
            {data.forecast_task_name} · Primary KPI: {primaryLabel} (
            {higher_is_better ? 'higher is better' : 'lower is better'}) · Min improvement{' '}
            {policy.min_improvement_pct}%
          </CardDescription>
        </CardHeader>

        <CardContent>
          <Stack gap={4}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                <Text variant="eyebrow" tone="muted">
                  Active champion
                </Text>
                <div className="mt-1 flex items-center gap-2">
                  <Text size="base" weight="semibold" truncate>
                    {policy.champion_algorithm
                      ? modelLabel(policy.champion_algorithm)
                      : 'Not elected yet'}
                  </Text>
                </div>
                {policy.champion_experiment_id ? (
                  <Link
                    href={`/experiments/${policy.champion_experiment_id}/results`}
                    className="mt-1 inline-flex items-center gap-1 text-xs text-(--accent-text)"
                  >
                    Experiment #{policy.champion_experiment_id}
                    <ExternalLink className="size-3" aria-hidden="true" />
                  </Link>
                ) : (
                  <Text size="xs" tone="muted" className="mt-1">
                    Run evaluation or promote a model
                  </Text>
                )}
              </div>

              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                <Text variant="eyebrow" tone="muted">
                  Champion {primaryLabel}
                </Text>
                <Text size="lg" weight="semibold" className="mt-1 tabular-nums">
                  {formatMetricVal(policy.champion_metric_value, policy.primary_metric)}
                </Text>
                <Text size="xs" tone="muted" className="mt-1">
                  Threshold: ≥ {policy.min_improvement_pct}% gain
                </Text>
              </div>

              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                <Text variant="eyebrow" tone="muted">
                  Last evaluated
                </Text>
                <Text size="sm" weight="medium" className="mt-1.5 tabular-nums">
                  {formatTimestamp(policy.last_evaluated_at)}
                </Text>
                <Text size="xs" tone="muted" className="mt-1">
                  {leaderboard.length} scored candidate
                  {leaderboard.length === 1 ? '' : 's'}
                </Text>
              </div>

              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                <Text variant="eyebrow" tone="muted">
                  Scheduled retrain
                </Text>
                <div className="mt-1.5 flex items-center gap-1.5">
                  <CalendarClock className="size-3.5 text-(--text-muted)" aria-hidden="true" />
                  <Text size="sm" weight="medium" className="tabular-nums">
                    {policy.retrain_cron || 'Manual only'}
                  </Text>
                </div>
                <Text size="xs" tone="muted" className="mt-1">
                  {policy.retrain_cron ? 'Cron expression active' : 'No cron schedule set'}
                </Text>
              </div>
            </div>

            {evaluationNote && (
              <Alert
                variant={evaluationNote.promoted ? 'success' : 'info'}
                size="compact"
                dismissible
                onDismiss={() => setEvaluationNote(null)}
                description={evaluationNote.reason}
              />
            )}

            {/* ── Collapsible Promotion Policy Drawer / Form ────────────────── */}
            <Collapse open={policyOpen}>
              <div className="rounded-lg border border-(--border-default) bg-(--surface-bg) p-4">
                <Stack gap={4}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <Text size="sm" weight="semibold">
                        Champion Promotion Policy
                      </Text>
                      <Text size="xs" tone="muted">
                        Control the primary KPI, promotion hurdle, and scheduled retrain cadence.
                      </Text>
                    </div>
                    <Button
                      variant="default"
                      size="sm"
                      onClick={() => void handleSavePolicy()}
                      disabled={savingPolicy}
                    >
                      {savingPolicy ? (
                        <Spinner size="xs" ariaLabel="Saving policy" />
                      ) : (
                        <CheckCircle2 className="size-3.5" aria-hidden="true" />
                      )}
                      Save Policy
                    </Button>
                  </div>

                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
                    <Field>
                      <FieldLabel htmlFor={`primary-metric-${taskId}`}>
                        Primary Metric
                      </FieldLabel>
                      <Select
                        value={primaryMetric}
                        onValueChange={(val) => setPrimaryMetric(val as ChampionMetric)}
                      >
                        <SelectTrigger id={`primary-metric-${taskId}`}>
                          <SelectValue placeholder="Select metric" />
                        </SelectTrigger>
                        <SelectContent>
                          {METRIC_OPTIONS.map((opt) => (
                            <SelectItem key={opt.value} value={opt.value}>
                              {opt.label} · {opt.direction}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </Field>

                    <Field>
                      <FieldLabel htmlFor={`min-improvement-${taskId}`}>
                        Min Improvement %
                      </FieldLabel>
                      <Input
                        id={`min-improvement-${taskId}`}
                        type="number"
                        min={0}
                        max={100}
                        step={0.5}
                        value={minImprovementPct}
                        onChange={(e) => setMinImprovementPct(e.target.value)}
                      />
                      <FieldDescription>
                        Required % gain over current champion.
                      </FieldDescription>
                    </Field>

                    <Field>
                      <FieldLabel htmlFor={`retrain-cron-${taskId}`}>
                        Retrain Cron (optional)
                      </FieldLabel>
                      <Input
                        id={`retrain-cron-${taskId}`}
                        type="text"
                        placeholder="0 2 * * *"
                        value={retrainCron}
                        onChange={(e) => setRetrainCron(e.target.value)}
                      />
                      <FieldDescription>
                        5-field cron (e.g. 0 2 * * * for 02:00 UTC).
                      </FieldDescription>
                    </Field>

                    <Field className="justify-center">
                      <FieldLabel>Automatic Promotion</FieldLabel>
                      <div className="pt-1">
                        <Switch
                          label={autoPromoteEnabled ? 'Enabled' : 'Disabled'}
                          checked={autoPromoteEnabled}
                          onCheckedChange={setAutoPromoteEnabled}
                        />
                      </div>
                      <FieldDescription>
                        Promote automatically when a challenger clears the hurdle.
                      </FieldDescription>
                    </Field>
                  </div>
                </Stack>
              </div>
            </Collapse>
          </Stack>
        </CardContent>
      </Card>

      {/* ── Ranked Model Leaderboard Table ─────────────────────────────────── */}
      <Card as="section" aria-label="Model leaderboard">
        <CardHeader
          action={
            <Button
              variant="ghost"
              size="sm"
              onClick={() => void refreshLeaderboard()}
              disabled={loading}
            >
              <RefreshCw
                className={cn('size-3.5', loading && 'animate-spin')}
                aria-hidden="true"
              />
              Refresh
            </Button>
          }
        >
          <div className="flex items-center gap-2">
            <TrendingUp className="size-4 text-(--accent-text)" aria-hidden="true" />
            <CardTitle>Per-Model Leaderboard</CardTitle>
          </div>
          <CardDescription>
            Completed runs ranked by {primaryLabel} (
            {higher_is_better ? 'highest first' : 'lowest first'}).
          </CardDescription>
        </CardHeader>

        <CardContent>
          {leaderboard.length === 0 ? (
            <EmptyState
              icon={<Trophy className="size-6" aria-hidden="true" />}
              title="No completed candidate runs yet"
              description={`Run this forecast task to score models on ${primaryLabel} and populate the leaderboard.`}
            />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Rank</TableHead>
                    <TableHead>Algorithm</TableHead>
                    <TableHead className="text-right">{primaryLabel}</TableHead>
                    <TableHead className="text-right">Delta vs Champion</TableHead>
                    <TableHead className="text-right">sMAPE / MAE / RMSE / R²</TableHead>
                    <TableHead>Role</TableHead>
                    <TableHead className="text-right">Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {leaderboard.map((entry) => {
                    const rowKey = `${entry.experiment_id}:${entry.algorithm}`
                    const isChamp = entry.role === 'champion'
                    const isPriorChamp = !isChamp && priorChampionKeys.has(rowKey)
                    const deltaInfo = formatDelta(
                      entry.delta_vs_champion,
                      entry.improvement_pct_vs_champion,
                      higher_is_better,
                    )
                    const isBusy = promotingKey === rowKey

                    return (
                      <TableRow
                        key={rowKey}
                        className={cn(isChamp && 'bg-(--interactive-selected-bg)/35')}
                      >
                        <TableCell className="font-mono font-semibold tabular-nums">
                          #{entry.rank}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col">
                            <Text size="sm" weight="medium">
                              {modelLabel(entry.algorithm)}
                            </Text>
                            <Link
                              href={`/experiments/${entry.experiment_id}/results`}
                              className="inline-flex items-center gap-1 text-xs text-(--text-muted) hover:text-(--accent-text)"
                            >
                              Run #{entry.experiment_id}
                              {entry.completed_at
                                ? ` · ${formatTimestamp(entry.completed_at)}`
                                : ''}
                            </Link>
                          </div>
                        </TableCell>
                        <TableCell className="text-right font-mono font-semibold tabular-nums">
                          {formatMetricVal(
                            entry.primary_metric_value,
                            entry.primary_metric,
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs tabular-nums">
                          {isChamp ? (
                            <Text as="span" size="xs" tone="muted">
                              Baseline
                            </Text>
                          ) : (
                            <Text
                              as="span"
                              size="xs"
                              className={cn(
                                deltaInfo.positive
                                  ? 'text-(--success-foreground)'
                                  : 'text-(--text-muted)',
                              )}
                            >
                              {deltaInfo.label}
                            </Text>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs tabular-nums text-(--text-soft)">
                          {formatMetricVal(entry.metrics.smape, 'smape')} /{' '}
                          {formatMetricVal(entry.metrics.mae)} /{' '}
                          {formatMetricVal(entry.metrics.rmse)} /{' '}
                          {formatMetricVal(entry.metrics.r2)}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge
                              variant={isChamp ? 'brand' : 'neutral'}
                              size="xs"
                            >
                              {isChamp ? 'Champion' : 'Challenger'}
                            </Badge>
                            {!isChamp && entry.beats_threshold && (
                              <Badge variant="success" size="xs">
                                Beats hurdle
                              </Badge>
                            )}
                          </div>
                        </TableCell>
                        <TableCell className="text-right">
                          {isChamp ? (
                            <Badge variant="outline" size="xs">
                              Active
                            </Badge>
                          ) : (
                            <Button
                              variant={entry.beats_threshold ? 'default' : 'outline'}
                              size="sm"
                              disabled={isBusy}
                              onClick={() =>
                                void handleManualPromote(
                                  entry,
                                  isPriorChamp ? 'rollback' : 'manual_promote',
                                )
                              }
                            >
                              {isBusy ? (
                                <Spinner size="xs" ariaLabel="Promoting model" />
                              ) : isPriorChamp ? (
                                <RotateCcw className="size-3" aria-hidden="true" />
                              ) : (
                                <Trophy className="size-3" aria-hidden="true" />
                              )}
                              {isPriorChamp ? 'Rollback' : 'Promote'}
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* ── Promotion Audit History Timeline ───────────────────────────────── */}
      <Card as="section" aria-label="Promotion history">
        <CardHeader>
          <div className="flex items-center gap-2">
            <History className="size-4 text-(--accent-text)" aria-hidden="true" />
            <CardTitle>Promotion Audit History</CardTitle>
          </div>
          <CardDescription>
            Immutable log of automatic, scheduled, manual, and rollback promotions.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {timelineItems.length === 0 ? (
            <Text size="sm" tone="muted">
              No champion promotions have been recorded for this task yet.
            </Text>
          ) : (
            <Timeline items={timelineItems} variant="card" />
          )}
        </CardContent>
      </Card>
    </Stack>
  )
}
