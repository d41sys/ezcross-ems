'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckCircle2,
  CircleAlert,
  Database,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  toast,
  type BadgeVariant,
} from '@/components/ui'
import {
  checkDatasetQuality,
  createAlertRule,
  deleteAlertRule,
  evaluateAlerts,
  getAlertRules,
  getAlertSummary,
  getDatasets,
  updateAlertRule,
  type AlertOperator,
  type AlertRule,
  type AlertRuleType,
  type AlertSummary,
  type DataQualityGrade,
  type Dataset,
  type DatasetQualityReport,
} from '@/lib/api'
import { formatRelativeTime } from '@/lib/formatters'

interface RuleTypePreset {
  label: string
  defaultMetric: string
  defaultOperator: AlertOperator
  defaultThreshold: string
  description: string
}

const RULE_TYPE_PRESETS: Record<AlertRuleType, RuleTypePreset> = {
  data_quality_low: {
    label: 'Data quality low',
    defaultMetric: 'quality_score',
    defaultOperator: 'lt',
    defaultThreshold: '80',
    description: 'Fires when continuous dataset quality score drops below threshold.',
  },
  forecast_degradation: {
    label: 'Forecast degradation',
    defaultMetric: 'degradation_pct',
    defaultOperator: 'gt',
    defaultThreshold: '20',
    description: 'Fires when 7-day SMAPE degrades above baseline by more than threshold %.',
  },
  forecast_drift: {
    label: 'Forecast drift',
    defaultMetric: 'smape',
    defaultOperator: 'gt',
    defaultThreshold: '15',
    description: 'Fires when rolling forecast error drifts beyond acceptable bounds.',
  },
  grid_limit_breach: {
    label: 'Grid limit breach',
    defaultMetric: 'peak_import_kw',
    defaultOperator: 'gt',
    defaultThreshold: '100',
    description: 'Fires when simulated peak grid power exceeds configured limit.',
  },
  run_failed: {
    label: 'Run failed',
    defaultMetric: 'status',
    defaultOperator: 'gte',
    defaultThreshold: '1',
    description: 'Fires when an experiment or simulation terminates with FAILED status.',
  },
}

const OPERATOR_LABELS: Record<AlertOperator, string> = {
  gt: '>',
  gte: '>=',
  lt: '<',
  lte: '<=',
}

const GRADE_BADGE_VARIANT: Record<DataQualityGrade, BadgeVariant> = {
  excellent: 'success',
  good: 'info',
  fair: 'warning',
  poor: 'danger',
}

function suggestedTestValue(rule: AlertRule): string {
  if (rule.operator === 'gt') return String(Number((rule.threshold + 5).toFixed(2)))
  if (rule.operator === 'gte') return String(rule.threshold)
  if (rule.operator === 'lt') return String(Number(Math.max(0, rule.threshold - 5).toFixed(2)))
  return String(rule.threshold)
}

export function AlertsClient() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [rules, setRules] = useState<AlertRule[]>([])
  const [summary, setSummary] = useState<AlertSummary | null>(null)
  const [datasets, setDatasets] = useState<Dataset[]>([])
  const [qualityByDataset, setQualityByDataset] = useState<Record<number, DatasetQualityReport>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // Create rule dialog state
  const [createOpen, setCreateOpen] = useState(false)
  const [newName, setNewName] = useState('')
  const [newRuleType, setNewRuleType] = useState<AlertRuleType>('data_quality_low')
  const [newMetric, setNewMetric] = useState(RULE_TYPE_PRESETS.data_quality_low.defaultMetric)
  const [newOperator, setNewOperator] = useState<AlertOperator>(
    RULE_TYPE_PRESETS.data_quality_low.defaultOperator,
  )
  const [newThreshold, setNewThreshold] = useState(
    RULE_TYPE_PRESETS.data_quality_low.defaultThreshold,
  )
  const [newCooldown, setNewCooldown] = useState('60')
  const [newEnabled, setNewEnabled] = useState(true)
  const [createError, setCreateError] = useState<string | null>(null)
  const [createSubmitting, setCreateSubmitting] = useState(false)

  // Test / Evaluate dialog state
  const [testingRule, setTestingRule] = useState<AlertRule | null>(null)
  const [testValue, setTestValue] = useState('')
  const [testSubmitting, setTestSubmitting] = useState(false)
  const [testResultMsg, setTestResultMsg] = useState<string | null>(null)

  // Delete dialog state
  const [deletingRule, setDeletingRule] = useState<AlertRule | null>(null)
  const [deletePending, setDeletePending] = useState(false)

  // Per-row pending trackers
  const [togglingRuleId, setTogglingRuleId] = useState<number | null>(null)
  const [checkingDatasetId, setCheckingDatasetId] = useState<number | null>(null)

  const fetchAll = useCallback(async (authToken: string) => {
    const [loadedRules, loadedSummary, loadedDatasets] = await Promise.all([
      getAlertRules(authToken),
      getAlertSummary(authToken),
      getDatasets(authToken),
    ])
    const cachedQuality: Record<number, DatasetQualityReport> = {}
    for (const ds of loadedDatasets) {
      if (ds.metadata_?.data_quality) {
        cachedQuality[ds.id] = ds.metadata_.data_quality
      }
    }
    return { loadedRules, loadedSummary, loadedDatasets, cachedQuality }
  }, [])

  const loadAll = useCallback(async () => {
    if (!token) return
    setError(null)
    try {
      const { loadedRules, loadedSummary, loadedDatasets, cachedQuality } =
        await fetchAll(token)
      setRules(loadedRules)
      setSummary(loadedSummary)
      setDatasets(loadedDatasets)
      setQualityByDataset(cachedQuality)
    } catch {
      setError('Failed to load alert rules and dataset quality overview.')
    } finally {
      setLoading(false)
    }
  }, [token, fetchAll])

  useEffect(() => {
    if (!token) return
    let cancelled = false
    fetchAll(token)
      .then(({ loadedRules, loadedSummary, loadedDatasets, cachedQuality }) => {
        if (cancelled) return
        setError(null)
        setRules(loadedRules)
        setSummary(loadedSummary)
        setDatasets(loadedDatasets)
        setQualityByDataset(cachedQuality)
      })
      .catch(() => {
        if (!cancelled) {
          setError('Failed to load alert rules and dataset quality overview.')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, fetchAll])

  function handleRuleTypeChange(nextType: AlertRuleType) {
    setNewRuleType(nextType)
    const preset = RULE_TYPE_PRESETS[nextType]
    setNewMetric(preset.defaultMetric)
    setNewOperator(preset.defaultOperator)
    setNewThreshold(preset.defaultThreshold)
  }

  function resetCreateForm() {
    setNewName('')
    setNewRuleType('data_quality_low')
    setNewMetric(RULE_TYPE_PRESETS.data_quality_low.defaultMetric)
    setNewOperator(RULE_TYPE_PRESETS.data_quality_low.defaultOperator)
    setNewThreshold(RULE_TYPE_PRESETS.data_quality_low.defaultThreshold)
    setNewCooldown('60')
    setNewEnabled(true)
    setCreateError(null)
  }

  async function handleCreateRule() {
    setCreateError(null)
    const trimmedName = newName.trim()
    const trimmedMetric = newMetric.trim()
    const parsedThreshold = Number(newThreshold)
    const parsedCooldown = Number(newCooldown)

    if (!trimmedName) {
      setCreateError('Rule name is required.')
      return
    }
    if (!trimmedMetric) {
      setCreateError('Metric name is required.')
      return
    }
    if (!Number.isFinite(parsedThreshold)) {
      setCreateError('Threshold must be a valid finite number.')
      return
    }
    if (!Number.isInteger(parsedCooldown) || parsedCooldown < 0 || parsedCooldown > 10080) {
      setCreateError('Cooldown must be an integer between 0 and 10,080 minutes.')
      return
    }

    setCreateSubmitting(true)
    try {
      const created = await createAlertRule(
        {
          name: trimmedName,
          rule_type: newRuleType,
          metric: trimmedMetric,
          operator: newOperator,
          threshold: parsedThreshold,
          cooldown_minutes: parsedCooldown,
          is_enabled: newEnabled,
        },
        token,
      )
      setRules((prev) => [created, ...prev])
      setCreateOpen(false)
      resetCreateForm()
      toast.success(`Alert rule "${created.name}" created.`)
      const refreshedSummary = await getAlertSummary(token)
      setSummary(refreshedSummary)
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : 'Failed to create alert rule.')
    } finally {
      setCreateSubmitting(false)
    }
  }

  async function handleToggleRule(rule: AlertRule, nextEnabled: boolean) {
    setTogglingRuleId(rule.id)
    try {
      const updated = await updateAlertRule(rule.id, { is_enabled: nextEnabled }, token)
      setRules((prev) => prev.map((r) => (r.id === rule.id ? updated : r)))
      const refreshedSummary = await getAlertSummary(token)
      setSummary(refreshedSummary)
    } catch {
      toast.error('Failed to update alert rule status.')
    } finally {
      setTogglingRuleId(null)
    }
  }

  async function handleConfirmDelete() {
    if (!deletingRule) return
    setDeletePending(true)
    try {
      await deleteAlertRule(deletingRule.id, token)
      setRules((prev) => prev.filter((r) => r.id !== deletingRule.id))
      toast.success(`Deleted alert rule "${deletingRule.name}".`)
      const refreshedSummary = await getAlertSummary(token)
      setSummary(refreshedSummary)
    } catch {
      toast.error('Failed to delete alert rule.')
    } finally {
      setDeletePending(false)
      setDeletingRule(null)
    }
  }

  function openTestDialog(rule: AlertRule) {
    setTestingRule(rule)
    setTestValue(suggestedTestValue(rule))
    setTestResultMsg(null)
  }

  async function handleRunEvaluation() {
    if (!testingRule) return
    const parsedVal = Number(testValue)
    if (!Number.isFinite(parsedVal)) {
      setTestResultMsg('Enter a valid numeric test value.')
      return
    }
    setTestSubmitting(true)
    setTestResultMsg(null)
    try {
      const result = await evaluateAlerts(
        {
          rule_type: testingRule.rule_type,
          metric: testingRule.metric,
          value: parsedVal,
          title: `Test alert: ${testingRule.name}`,
          body: `Manual rule evaluation with ${testingRule.metric} = ${parsedVal}.`,
        },
        token,
      )
      if (result.notifications_created > 0) {
        toast.success(
          `Triggered ${result.triggered_rule_ids.length} rule(s) and created ${result.notifications_created} notification(s).`,
        )
        setTestResultMsg(
          `Triggered ${result.triggered_rule_ids.length} rule(s); ${result.notifications_created} notification(s) sent.`,
        )
      } else if (result.skipped_cooldown_rule_ids.length > 0) {
        setTestResultMsg(
          `Condition matched, but rule is within its ${testingRule.cooldown_minutes}m cooldown window.`,
        )
      } else {
        setTestResultMsg('Condition did not breach any enabled rules for this metric.')
      }
      const [refreshedRules, refreshedSummary] = await Promise.all([
        getAlertRules(token),
        getAlertSummary(token),
      ])
      setRules(refreshedRules)
      setSummary(refreshedSummary)
    } catch (err) {
      setTestResultMsg(err instanceof Error ? err.message : 'Evaluation failed.')
    } finally {
      setTestSubmitting(false)
    }
  }

  async function handleRunQualityCheck(dataset: Dataset) {
    setCheckingDatasetId(dataset.id)
    try {
      const report = await checkDatasetQuality(dataset.id, token, { notify: true })
      setQualityByDataset((prev) => ({ ...prev, [dataset.id]: report }))
      if (report.notifications_created > 0) {
        toast.warning(
          `${dataset.name}: quality score ${report.overall_score.toFixed(1)}/100 (${report.grade}) triggered ${report.notifications_created} alert notification(s).`,
        )
      } else {
        toast.success(
          `${dataset.name}: quality score ${report.overall_score.toFixed(1)}/100 (${report.grade}).`,
        )
      }
      const refreshedSummary = await getAlertSummary(token)
      setSummary(refreshedSummary)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : `Quality check failed for ${dataset.name}.`)
    } finally {
      setCheckingDatasetId(null)
    }
  }

  const activeRulesCount = summary?.enabled_rules ?? rules.filter((r) => r.is_enabled).length
  const totalRulesCount = summary?.total_rules ?? rules.length
  const unreadAlertsCount = summary?.unread_alerts_count ?? 0
  const recentTriggered = summary?.recent_triggered ?? []

  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Alerts & Data Quality"
          description="Manage threshold alert rules wired to notifications and monitor continuous dataset quality scores."
          actions={
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void loadAll()}
                disabled={loading}
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                Refresh
              </Button>
              <Button
                type="button"
                size="sm"
                onClick={() => {
                  resetCreateForm()
                  setCreateOpen(true)
                }}
              >
                <Plus className="size-4" aria-hidden="true" />
                New alert rule
              </Button>
            </div>
          }
        />
      }
    >
      <div className="flex flex-col gap-6">
        {error && <Alert variant="danger" description={error} />}

        {/* KPI summary strip */}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <ShieldCheck className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                Active Rules
              </CardDescription>
              <CardTitle className="font-mono text-2xl tabular-nums">
                {loading ? <Skeleton className="h-7 w-16" /> : `${activeRulesCount} / ${totalRulesCount}`}
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-0">
              <Text size="xs" tone="muted">
                Enabled rules evaluating incoming telemetry & runs
              </Text>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <Bell className="size-3.5 text-(--warning-foreground)" aria-hidden="true" />
                Unread Alerts
              </CardDescription>
              <CardTitle className="font-mono text-2xl tabular-nums">
                {loading ? <Skeleton className="h-7 w-12" /> : unreadAlertsCount}
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-0">
              <Text size="xs" tone="muted">
                Unread alert notifications waiting in your inbox
              </Text>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <Activity className="size-3.5 text-(--danger-foreground)" aria-hidden="true" />
                Recently Triggered
              </CardDescription>
              <CardTitle className="font-mono text-2xl tabular-nums">
                {loading ? <Skeleton className="h-7 w-12" /> : recentTriggered.length}
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-0">
              <Text size="xs" tone="muted">
                Latest alert events emitted across workspaces
              </Text>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <Database className="size-3.5 text-(--info-foreground)" aria-hidden="true" />
                Datasets Tracked
              </CardDescription>
              <CardTitle className="font-mono text-2xl tabular-nums">
                {loading ? <Skeleton className="h-7 w-12" /> : datasets.length}
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-0">
              <Text size="xs" tone="muted">
                {Object.keys(qualityByDataset).length} scored with continuous quality metrics
              </Text>
            </CardContent>
          </Card>
        </div>

        {/* Main tabbed workbench */}
        <Tabs defaultValue="rules" className="flex flex-col gap-4">
          <TabsList className="w-fit">
            <TabsTrigger value="rules" className="gap-1.5">
              <Bell className="size-3.5" aria-hidden="true" />
              Alert Rules
              <Badge variant="neutral" size="xs" mono>
                {rules.length}
              </Badge>
            </TabsTrigger>
            <TabsTrigger value="quality" className="gap-1.5">
              <Database className="size-3.5" aria-hidden="true" />
              Dataset Data Quality
              <Badge variant="neutral" size="xs" mono>
                {datasets.length}
              </Badge>
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: Alert Rules */}
          <TabsContent value="rules" className="flex flex-col gap-5">
            {loading ? (
              <div className="flex flex-col gap-2">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} className="h-14 w-full rounded-lg" />
                ))}
              </div>
            ) : rules.length === 0 ? (
              <EmptyState
                icon={<Bell className="size-5" aria-hidden="true" />}
                title="No alert rules configured"
                description="Create a rule to receive automatic notifications on forecast degradation, grid limit breaches, failed runs, or low dataset quality."
                action={
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      resetCreateForm()
                      setCreateOpen(true)
                    }}
                  >
                    <Plus className="size-4" aria-hidden="true" />
                    Create first rule
                  </Button>
                }
              />
            ) : (
              <Card>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Rule</TableHead>
                        <TableHead>Type</TableHead>
                        <TableHead>Condition</TableHead>
                        <TableHead>Cooldown</TableHead>
                        <TableHead>Last triggered</TableHead>
                        <TableHead>Enabled</TableHead>
                        <TableHead className="text-right">Actions</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {rules.map((rule) => (
                        <TableRow key={rule.id}>
                          <TableCell>
                            <Text size="sm" weight="medium">
                              {rule.name}
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Badge variant="neutral" size="sm">
                              {RULE_TYPE_PRESETS[rule.rule_type]?.label ?? rule.rule_type}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <Text as="span" mono size="xs">
                              {rule.metric} {OPERATOR_LABELS[rule.operator]} {rule.threshold}
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Text as="span" mono size="xs" tone="soft">
                              {rule.cooldown_minutes}m
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Text as="span" size="xs" tone="muted">
                              {rule.last_triggered_at
                                ? formatRelativeTime(rule.last_triggered_at)
                                : 'Never'}
                            </Text>
                          </TableCell>
                          <TableCell>
                            <Switch
                              checked={rule.is_enabled}
                              loading={togglingRuleId === rule.id}
                              ariaLabel={`Toggle rule ${rule.name}`}
                              onCheckedChange={(checked) => void handleToggleRule(rule, checked)}
                            />
                          </TableCell>
                          <TableCell className="text-right">
                            <div className="inline-flex items-center justify-end gap-1">
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                onClick={() => openTestDialog(rule)}
                              >
                                <Play className="size-3.5" aria-hidden="true" />
                                Evaluate
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label={`Delete rule ${rule.name}`}
                                onClick={() => setDeletingRule(rule)}
                              >
                                <Trash2 className="size-3.5 text-(--danger-foreground)" aria-hidden="true" />
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            )}

            {/* Recently triggered alerts feed */}
            {recentTriggered.length > 0 && (
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm">Recently triggered alerts</CardTitle>
                  <CardDescription>
                    Most recent notifications generated by active alert rules
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-col gap-2 pt-0">
                  {recentTriggered.map((item) => (
                    <div
                      key={item.id}
                      className="flex items-start justify-between gap-3 rounded-md border border-(--border-subtle) px-3 py-2.5"
                    >
                      <div className="flex min-w-0 items-start gap-2.5">
                        <CircleAlert
                          className="mt-0.5 size-4 shrink-0 text-(--warning-foreground)"
                          aria-hidden="true"
                        />
                        <div className="flex min-w-0 flex-col gap-0.5">
                          <Text size="sm" weight="medium">
                            {item.title}
                          </Text>
                          {item.body && (
                            <Text size="xs" tone="soft">
                              {item.body}
                            </Text>
                          )}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {!item.read && (
                          <Badge variant="brand" size="xs">
                            Unread
                          </Badge>
                        )}
                        <Text as="span" mono size="xs" tone="muted">
                          {formatRelativeTime(item.created_at)}
                        </Text>
                      </div>
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Tab 2: Dataset Data Quality */}
          <TabsContent value="quality" className="flex flex-col gap-4">
            {loading ? (
              <div className="flex flex-col gap-3">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} className="h-24 w-full rounded-lg" />
                ))}
              </div>
            ) : datasets.length === 0 ? (
              <EmptyState
                icon={<Database className="size-5" aria-hidden="true" />}
                title="No datasets uploaded yet"
                description="Upload time-series datasets in the Library to run continuous data-quality checks and feed low-quality alert rules."
              />
            ) : (
              <div className="flex flex-col gap-3">
                {datasets.map((ds) => {
                  const report = qualityByDataset[ds.id]
                  const isChecking = checkingDatasetId === ds.id
                  return (
                    <Card key={ds.id}>
                      <CardHeader className="pb-3">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="flex flex-col gap-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <CardTitle className="text-sm">{ds.name}</CardTitle>
                              <Badge variant="neutral" size="xs">
                                {ds.category}
                              </Badge>
                              {report ? (
                                <Badge variant={GRADE_BADGE_VARIANT[report.grade]} size="sm" mono>
                                  {report.overall_score.toFixed(1)} / 100 · {report.grade}
                                </Badge>
                              ) : (
                                <Badge variant="outline" size="sm">
                                  Not checked
                                </Badge>
                              )}
                            </div>
                            <CardDescription>
                              {ds.row_count !== null ? `${ds.row_count.toLocaleString()} rows` : 'CSV dataset'}
                              {report ? ` · Checked ${formatRelativeTime(report.checked_at)}` : ''}
                            </CardDescription>
                          </div>

                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={isChecking}
                            onClick={() => void handleRunQualityCheck(ds)}
                          >
                            <RefreshCw
                              className={`size-3.5 ${isChecking ? 'animate-spin' : ''}`}
                              aria-hidden="true"
                            />
                            {isChecking ? 'Checking…' : 'Run Quality Check'}
                          </Button>
                        </div>
                      </CardHeader>

                      {report && (
                        <CardContent className="flex flex-col gap-3 pt-0">
                          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                            <div className="rounded-md border border-(--border-subtle) px-3 py-2">
                              <Text size="xs" tone="muted">
                                Missing
                              </Text>
                              <Text mono size="sm" weight="semibold">
                                {report.missing_pct.toFixed(2)}%
                              </Text>
                            </div>
                            <div className="rounded-md border border-(--border-subtle) px-3 py-2">
                              <Text size="xs" tone="muted">
                                Timestamp Gaps
                              </Text>
                              <Text mono size="sm" weight="semibold">
                                {report.gap_count}
                              </Text>
                            </div>
                            <div className="rounded-md border border-(--border-subtle) px-3 py-2">
                              <Text size="xs" tone="muted">
                                Spikes
                              </Text>
                              <Text mono size="sm" weight="semibold">
                                {report.spike_count}
                              </Text>
                            </div>
                            <div className="rounded-md border border-(--border-subtle) px-3 py-2">
                              <Text size="xs" tone="muted">
                                Stuck Sensors
                              </Text>
                              <Text mono size="sm" weight="semibold">
                                {report.stuck_run_count} ({report.stuck_points} pts)
                              </Text>
                            </div>
                            <div className="rounded-md border border-(--border-subtle) px-3 py-2">
                              <Text size="xs" tone="muted">
                                Out of Bounds
                              </Text>
                              <Text mono size="sm" weight="semibold">
                                {report.out_of_bounds_count}
                              </Text>
                            </div>
                          </div>

                          {report.issues.length > 0 ? (
                            <div className="flex flex-col gap-1.5">
                              {report.issues.slice(0, 6).map((issue, idx) => (
                                <div
                                  key={`${issue.code}-${issue.column ?? idx}-${idx}`}
                                  className="flex items-center gap-2 text-xs text-(--text-soft)"
                                >
                                  <AlertTriangle
                                    className={`size-3.5 shrink-0 ${
                                      issue.severity === 'critical'
                                        ? 'text-(--danger-foreground)'
                                        : 'text-(--warning-foreground)'
                                    }`}
                                    aria-hidden="true"
                                  />
                                  <Text as="span" size="xs" tone="soft">
                                    {issue.message}
                                  </Text>
                                </div>
                              ))}
                            </div>
                          ) : (
                            <div className="flex items-center gap-2 text-xs text-(--success-foreground)">
                              <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />
                              <Text as="span" size="xs" tone="soft">
                                No anomalies detected across {report.columns_checked} numeric column(s).
                              </Text>
                            </div>
                          )}
                        </CardContent>
                      )}
                    </Card>
                  )
                })}
              </div>
            )}
          </TabsContent>
        </Tabs>
      </div>

      {/* Create Alert Rule Dialog */}
      <Dialog
        open={createOpen}
        onOpenChange={(open) => {
          setCreateOpen(open)
          if (!open) resetCreateForm()
        }}
      >
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>Create alert rule</DialogTitle>
            <DialogDescription>
              Define a metric threshold that emits an in-app notification when breached.
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-3.5">
            {createError && <Alert variant="danger" size="compact" description={createError} />}

            <Input
              id="alert-rule-name"
              label="Rule name"
              placeholder="Low dataset quality warning"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />

            <div className="flex flex-col gap-1.5">
              <FieldLabel htmlFor="alert-rule-type">Rule type</FieldLabel>
              <Select
                value={newRuleType}
                onValueChange={(v) => handleRuleTypeChange(v as AlertRuleType)}
              >
                <SelectTrigger id="alert-rule-type">
                  <SelectValue placeholder="Select rule type" />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(RULE_TYPE_PRESETS) as AlertRuleType[]).map((key) => (
                    <SelectItem key={key} value={key}>
                      {RULE_TYPE_PRESETS[key].label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Text size="xs" tone="muted">
                {RULE_TYPE_PRESETS[newRuleType].description}
              </Text>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <Input
                id="alert-rule-metric"
                label="Metric"
                placeholder="quality_score"
                value={newMetric}
                onChange={(e) => setNewMetric(e.target.value)}
              />

              <div className="flex flex-col gap-1.5">
                <FieldLabel htmlFor="alert-rule-operator">Operator</FieldLabel>
                <Select
                  value={newOperator}
                  onValueChange={(v) => setNewOperator(v as AlertOperator)}
                >
                  <SelectTrigger id="alert-rule-operator">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="gt">&gt; Greater than</SelectItem>
                    <SelectItem value="gte">&gt;= Greater or equal</SelectItem>
                    <SelectItem value="lt">&lt; Less than</SelectItem>
                    <SelectItem value="lte">&lt;= Less or equal</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <Input
                id="alert-rule-threshold"
                label="Threshold"
                type="number"
                step="any"
                value={newThreshold}
                onChange={(e) => setNewThreshold(e.target.value)}
              />
            </div>

            <div className="grid items-end gap-3 sm:grid-cols-2">
              <Input
                id="alert-rule-cooldown"
                label="Cooldown (minutes)"
                type="number"
                min={0}
                max={10080}
                value={newCooldown}
                onChange={(e) => setNewCooldown(e.target.value)}
              />
              <div className="pb-1">
                <Switch
                  checked={newEnabled}
                  label="Enabled immediately"
                  onCheckedChange={setNewEnabled}
                />
              </div>
            </div>
          </DialogBody>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateOpen(false)}
              disabled={createSubmitting}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={() => void handleCreateRule()}
              disabled={createSubmitting}
            >
              {createSubmitting ? 'Creating…' : 'Create rule'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Evaluate / Test Rule Dialog */}
      <Dialog
        open={testingRule !== null}
        onOpenChange={(open) => {
          if (!open) {
            setTestingRule(null)
            setTestResultMsg(null)
          }
        }}
      >
        <DialogContent size="sm">
          <DialogHeader>
            <DialogTitle>Evaluate alert rule</DialogTitle>
            <DialogDescription>
              {testingRule
                ? `Test "${testingRule.name}" (${testingRule.metric} ${OPERATOR_LABELS[testingRule.operator]} ${testingRule.threshold}).`
                : ''}
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="flex flex-col gap-3">
            <Input
              id="alert-test-value"
              label={testingRule ? `Metric value (${testingRule.metric})` : 'Metric value'}
              type="number"
              step="any"
              value={testValue}
              onChange={(e) => setTestValue(e.target.value)}
            />
            {testResultMsg && <Alert variant="info" size="compact" description={testResultMsg} />}
          </DialogBody>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setTestingRule(null)}
              disabled={testSubmitting}
            >
              Close
            </Button>
            <Button
              type="button"
              onClick={() => void handleRunEvaluation()}
              disabled={testSubmitting}
            >
              {testSubmitting ? 'Evaluating…' : 'Run evaluation'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Rule Confirm Dialog */}
      <ConfirmDialog
        open={deletingRule !== null}
        onOpenChange={(open) => {
          if (!open) setDeletingRule(null)
        }}
        title="Delete alert rule"
        itemKind="Alert rule"
        itemName={deletingRule?.name ?? 'Selected rule'}
        description="This permanently removes the alert rule."
        consequence="Existing notifications generated by this rule remain in your notification history."
        confirmLoading={deletePending}
        onConfirm={() => void handleConfirmDelete()}
      />
    </DashboardPageShell>
  )
}
