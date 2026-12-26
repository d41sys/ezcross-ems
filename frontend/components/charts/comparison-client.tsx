'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { AlertTriangle, BarChart3, CheckCircle2 } from '@/components/ui/solar-icons'

import {
  ComparisonKpiTable,
  type ComparisonKpiColumn,
  type ComparisonKpiRow,
} from '@/components/charts/comparison-kpi-table'
import { missingProfiles, startYear } from '@/components/charts/comparison-profiles'
import { HourlyDispatchChart } from '@/components/charts/hourly-dispatch-chart'
import { useComparisonDispatch, useComparisons, useComparisonStatus } from '@/hooks/use-comparison'
import {
  Alert,
  Badge,
  Button,
  Card,
  Collapse,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  FieldLabel,
  FileUpload,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SkeletonCard,
  SkeletonTable,
  Spinner,
  Text,
  type BadgeStatus,
  type BadgeVariant,
} from '@/components/ui'
import {
  ApiError,
  createComparison,
  getBuildings,
  getEnvironment,
  getBuildingProfiles,
  uploadDemandProfile,
  uploadPvProfile,
  type Building,
  type BuildingProfileKind,
  type BuildingProfileSummary,
  type ComparisonCreate,
  type Environment,
} from '@/lib/api'

const PROFILE_UPLOADS: { kind: BuildingProfileKind; label: string; badge: BadgeVariant }[] = [
  { kind: 'demand', label: 'Demand profile', badge: 'electric_demand' },
  { kind: 'pv', label: 'PV profile', badge: 'pv_generation' },
]

/** Header summary chips, keyed by the API status. */
const STATUS_SUMMARY: Array<{ key: string; status: BadgeStatus; label: string }> = [
  { key: 'COMPLETED', status: 'completed', label: 'Completed' },
  { key: 'RUNNING', status: 'running', label: 'Running' },
  { key: 'PENDING', status: 'pending', label: 'Pending' },
  { key: 'FAILED', status: 'failed', label: 'Failed' },
]

const ALGORITHM_COLUMNS: ComparisonKpiColumn[] = [
  { id: 'rule_based', label: 'Rule-based' },
  { id: 'milp', label: 'MILP' },
  { id: 'mpc', label: 'Rolling MPC' },
]

const COMPARISON_KPI_ROWS: Array<Omit<ComparisonKpiRow, 'values'>> = [
  { key: 'import_kwh', label: 'Grid import', unit: 'kWh', better: 'lower' },
  { key: 'export_kwh', label: 'Grid export', unit: 'kWh', better: 'lower' },
  { key: 'peak_kw', label: 'Peak demand', unit: 'kW', better: 'lower' },
  { key: 'self_suff_pct', label: 'Self-sufficiency', unit: '%', better: 'higher' },
  { key: 'self_cons_pct', label: 'Self-consumption', unit: '%', better: 'higher' },
]

const DEFAULT_FORM: ComparisonCreate = {
  year: 2021,
  pv_factor: 3,
  bat_capacity_kwh: 200,
  bat_power_kw: 100,
  soc_min: 0.2,
  soc_max: 0.9,
  soc_initial: 0.5,
  charge_efficiency: 0.95,
  discharge_efficiency: 0.95,
  power_contract_kw: 100,
  mpc_horizon_hours: 24,
  mpc_step_hours: 4,
}

interface ComparisonClientProps {
  environmentId: number
}

/** Converts raw backend Pydantic validation traces into a concise, readable summary. */
function formatComparisonError(raw: string): string {
  const cleaned = raw.replace(/\s*For further information visit https?:\/\/\S+/gi, '').trim()
  const pydanticMatch = cleaned.match(
    /validation error for (\S+)\s+([a-z0-9_.-]+)\s+([^\[]+?)(?:\s*\[[^\]]*input_value=([^,\]]+)[^\]]*\])?$/i,
  )
  if (pydanticMatch) {
    const [, , field, reason, value] = pydanticMatch
    const label = field.replaceAll('_', ' ')
    const num = value !== undefined && Number.isFinite(Number(value)) ? Number(value).toFixed(2) : value?.trim()
    return `Result validation failed for ${label}${num ? ` (${num})` : ''}: ${reason.trim()}.`
  }
  return cleaned
}

export function ComparisonClient({ environmentId }: ComparisonClientProps) {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [environment, setEnvironment] = useState<Environment | null>(null)
  const [buildings, setBuildings] = useState<Building[]>([])
  const [selectedBuildingId, setSelectedBuildingId] = useState<number | null>(null)
  /** What is stored for one building (`null`: it could not be loaded), with that building's id. */
  const [stored, setStored] = useState<{ buildingId: number; profiles: BuildingProfileSummary[] | null } | null>(null)
  const [form, setForm] = useState<ComparisonCreate>(DEFAULT_FORM)
  const [selectedComparisonId, setSelectedComparisonId] = useState<number | null>(null)
  const [baselineIndex, setBaselineIndex] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [uploadingKind, setUploadingKind] = useState<BuildingProfileKind | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)

  const showProfiles = (buildingId: number, profiles: BuildingProfileSummary[]) => {
    setStored({ buildingId, profiles })
    setForm((current) => ({ ...current, year: startYear(profiles, current.year) }))
  }

  const handleUploadProfile = async (kind: BuildingProfileKind, file: File) => {
    if (!token || !selectedBuildingId) return
    setUploadingKind(kind)
    setUploadError(null)
    try {
      await (kind === 'demand' ? uploadDemandProfile : uploadPvProfile)(token, selectedBuildingId, file)
      showProfiles(selectedBuildingId, await getBuildingProfiles(token, selectedBuildingId))
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : `Failed to upload ${kind} profile`)
    } finally {
      setUploadingKind(null)
    }
  }

  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    let cancelled = false
    const load = async () => {
      setLoading(true)
      try {
        const [nextEnvironment, nextBuildings] = await Promise.all([
          getEnvironment(token, environmentId),
          getBuildings(token, environmentId),
        ])
        if (cancelled) return
        setEnvironment(nextEnvironment)
        setBuildings(nextBuildings)
        setSelectedBuildingId((current) => current ?? nextBuildings[0]?.id ?? null)
        setError(null)
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load comparison page')
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [environmentId, status, token])

  useEffect(() => {
    if (!selectedBuildingId || !token) return
    let cancelled = false
    void getBuildingProfiles(token, selectedBuildingId)
      .then((next) => {
        if (!cancelled) showProfiles(selectedBuildingId, next)
      })
      .catch(() => {
        if (!cancelled) setStored({ buildingId: selectedBuildingId, profiles: null })
      })
    return () => {
      cancelled = true
    }
  }, [selectedBuildingId, token])

  const { comparisons, loading: comparisonsLoading, error: comparisonsError, refetch } = useComparisons(selectedBuildingId, token)
  const activeComparisonId = selectedComparisonId ?? comparisons[0]?.id ?? null
  const { comparison, error: comparisonError } = useComparisonStatus(activeComparisonId, token)
  const { dispatch, loading: dispatchLoading, error: dispatchError } = useComparisonDispatch(
    activeComparisonId,
    token,
    comparison?.status === 'COMPLETED',
  )

  /** `undefined` while the selected building's profiles are loading, `null` when that failed. */
  const profiles = stored?.buildingId === selectedBuildingId ? stored?.profiles : undefined
  const missing = profiles ? missingProfiles(profiles, form.year) : null
  const canRun = missing === ''

  const handleRun = async () => {
    if (!selectedBuildingId) return
    setSubmitting(true)
    try {
      const created = await createComparison(token, selectedBuildingId, form)
      setSelectedComparisonId(created.id)
      await refetch()
      setError(null)
    } catch (err) {
      if (err instanceof ApiError) {
        const detail =
          typeof err.body === 'object' && err.body && 'detail' in err.body
            ? String((err.body as Record<string, unknown>).detail)
            : err.message
        setError(detail)
      } else {
        setError(err instanceof Error ? err.message : 'Failed to create comparison')
      }
    } finally {
      setSubmitting(false)
    }
  }

  if (loading) return <ComparisonClientSkeleton />

  const statusCount = comparisons.reduce<Record<string, number>>((acc, comp) => {
    acc[comp.status] = (acc[comp.status] ?? 0) + 1
    return acc
  }, {})

  const setNumber = (key: keyof ComparisonCreate) => (value: number) =>
    setForm((current) => ({ ...current, [key]: value }))

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            size="sm"
            title="Algorithm comparison"
            description={`${environment?.name ?? 'Environment'} · Rule-based, MILP, and Rolling MPC strategies for measured building profiles`}
            stats={
              comparisons.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Text size="xs" tone="soft">
                    <Text as="span" mono tone="default">{comparisons.length}</Text> comparison
                    {comparisons.length !== 1 ? 's' : ''}
                  </Text>
                  {STATUS_SUMMARY.map(({ key, status, label }) =>
                    statusCount[key] ? (
                      <Badge key={key} status={status} size="xs">
                        <Text as="span" mono>{statusCount[key]}</Text> {label}
                      </Badge>
                    ) : null,
                  )}
                </div>
              ) : null
            }
          />
        </div>

        {/* ── Run form + Profile upload ── */}
        <section className="grid gap-3 lg:grid-cols-[1.2fr_0.8fr]">
          <Card as="section" rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
          <CardHeader
            action={comparisonsLoading ? <Spinner size="sm" aria-label="Loading comparisons" /> : null}
          >
            <CardTitle>Run new comparison</CardTitle>
            <CardDescription>
              Pick a building, confirm its uploaded profiles, and launch the three-algorithm run.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="grid gap-4 md:grid-cols-2">
              <Field className="gap-1.5">
                <FieldLabel htmlFor="comparison-building">Building</FieldLabel>
                <Select
                  value={String(selectedBuildingId ?? '')}
                  onValueChange={(value) => setSelectedBuildingId(Number(value))}
                >
                  <SelectTrigger id="comparison-building" aria-label="Building">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {buildings.map((building) => (
                      <SelectItem key={building.id} value={String(building.id)}>
                        {building.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Input label="Year" type="number" stepper value={form.year} onValueChange={setNumber('year')} />
              <Input
                label="Battery capacity"
                type="number"
                stepper
                step={10}
                unit="kWh"
                value={form.bat_capacity_kwh}
                onValueChange={setNumber('bat_capacity_kwh')}
              />
              <Input
                label="Battery power"
                type="number"
                stepper
                step={10}
                unit="kW"
                value={form.bat_power_kw}
                onValueChange={setNumber('bat_power_kw')}
              />
              <Input
                label="PV factor"
                type="number"
                stepper
                step={0.1}
                unit="×"
                value={form.pv_factor}
                onValueChange={setNumber('pv_factor')}
              />
              <Input
                label="Contract power"
                type="number"
                stepper
                step={10}
                unit="kW"
                value={form.power_contract_kw}
                onValueChange={setNumber('power_contract_kw')}
              />
            </div>

            <div className="flex flex-wrap items-stretch gap-3">
              <Alert
                variant={canRun ? 'success' : profiles === undefined ? 'neutral' : 'warning'}
                size="compact"
                className="min-w-0 flex-[1_1_16rem] items-center"
                icon={canRun ? <CheckCircle2 aria-hidden="true" /> : <AlertTriangle aria-hidden="true" />}
                description={
                  canRun
                    ? `Demand + PV profiles ready for ${form.year}`
                    : missing || (selectedBuildingId === null
                      ? error ? 'The buildings could not be loaded' : 'Add a building to this environment first'
                      : profiles === null
                        ? 'The profiles of this building could not be loaded. Try again in a moment.'
                        : 'Checking the profiles…')
                }
              />
              <Button
                type="button"
                className="h-auto min-h-9 max-sm:w-full"
                onClick={() => void handleRun()}
                disabled={!canRun}
                loading={submitting}
              >
                Run comparison
              </Button>
            </div>

            {comparison && (
              <div className="flex flex-col gap-1.5 border-t border-(--border-subtle) pt-4">
                <div className="flex items-center gap-2">
                  <Text variant="eyebrow" tone="muted">Status</Text>
                  <Badge status={comparison.status} size="sm" />
                </div>
                {comparison.error_message && (
                  <Alert
                    variant="danger"
                    size="compact"
                    className="mt-1"
                    description={formatComparisonError(comparison.error_message)}
                  />
                )}
              </div>
            )}

            {error && <Alert variant="danger" description={error} />}
          </CardContent>
        </Card>

        <Collapse open={Boolean(selectedBuildingId)} innerClassName="flex flex-col">
          <Card as="section" rounded="xl" className="flex-1 border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader>
              <CardTitle>Data profiles</CardTitle>
              <CardDescription>Upload measured full-year hourly demand and PV CSVs for this building.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {PROFILE_UPLOADS.map(({ kind, label, badge }) => {
                const uploaded = (profiles ?? []).filter((item) => item.kind === kind)
                return (
                  <div
                    key={kind}
                    className="flex items-center justify-between gap-4 border-t border-(--border-subtle) pt-3 first:border-t-0 first:pt-0"
                  >
                    <div className="flex min-w-0 flex-col gap-1">
                      <Text size="sm" weight="semibold" className="whitespace-nowrap">{label}</Text>
                      {uploaded.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {uploaded.map((profile) => (
                            <Badge key={profile.year} variant={badge} size="sm" mono>
                              {profile.year} · {profile.row_count}h
                            </Badge>
                          ))}
                        </div>
                      ) : (
                        <Text size="xs" tone="muted">
                          {profiles === undefined ? 'Checking…' : profiles === null ? 'Could not be loaded' : 'Not uploaded'}
                        </Text>
                      )}
                    </div>
                    <FileUpload
                      inputLabel={`${label} CSV`}
                      accept=".csv,text/csv"
                      disabled={uploadingKind !== null}
                      onSelect={(file) => void handleUploadProfile(kind, file)}
                      buttonSize="sm"
                      icon={uploadingKind === kind ? <Spinner variant="ring" size="xs" /> : undefined}
                    >
                      {uploaded.length > 0 ? 'Replace' : 'Upload'}
                    </FileUpload>
                  </div>
                )
              })}
              {uploadError ? <Alert variant="danger" description={uploadError} /> : null}
            </CardContent>
          </Card>
        </Collapse>
      </section>

      {(comparisonsError || comparisonError) && (
        <Alert
          variant="danger"
          title={comparisonsError ? 'The comparisons of this building could not be loaded' : 'This comparison could not be loaded'}
          description="It may already have results. Reload the page to try again."
        />
      )}

      {/* ── Results section ── */}
      {comparisons.length > 0 && (
        <section
          className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none"
          aria-labelledby="comparison-results-heading"
        >
          <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-(--border-subtle) px-4 py-3">
            <div className="flex flex-wrap items-baseline gap-2">
              <Text as="h2" id="comparison-results-heading" size="sm" weight="semibold" className="text-(--text-default)">
                Results
              </Text>
              <Text size="xs" tone="muted">
                Baseline: {ALGORITHM_COLUMNS[baselineIndex]?.label ?? 'Rule-based'}
              </Text>
            </div>
            <Select
              value={String(activeComparisonId ?? '')}
              onValueChange={(value) => setSelectedComparisonId(Number(value))}
            >
              <SelectTrigger aria-label="Comparison" className="w-fit min-w-52 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {comparisons.map((item) => (
                  <SelectItem key={item.id} value={String(item.id)}>
                    Comparison #{item.id} · {item.status}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-col gap-3.5 p-3.5">
            <ComparisonKpiTable
              columns={ALGORITHM_COLUMNS}
              baselineColumnIndex={baselineIndex}
              onSelectBaseline={setBaselineIndex}
              rows={COMPARISON_KPI_ROWS.map((row) => ({
                ...row,
                values: [comparison?.rule_based_kpis, comparison?.milp_kpis, comparison?.mpc_kpis].map(
                  (kpis) => kpis?.[row.key] ?? null,
                ),
              }))}
            />

            {dispatch && comparison?.status === 'COMPLETED' ? (
              <HourlyDispatchChart
                dispatch={dispatch}
                // Limits and capacity of the run being shown, not the (possibly edited) form.
                batteryCapacityKwh={comparison.bat_capacity_kwh}
                socMinPct={comparison.soc_min * 100}
                socMaxPct={comparison.soc_max * 100}
              />
            ) : dispatchError ? (
              <Alert variant="danger" description="The hourly dispatch of this comparison could not be loaded. Reload the page to try again." />
            ) : comparisonError ? null : (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={dispatchLoading ? <Spinner size="md" /> : <BarChart3 aria-hidden="true" />}
                title={dispatchLoading ? 'Loading hourly dispatch charts…' : 'No hourly dispatch yet'}
                description={
                  dispatchLoading ? undefined : 'Run or select a completed comparison to see the hourly dispatch charts.'
                }
              />
            )}
          </div>
        </section>
      )}
      </div>
    </div>
  )
}

/** Page skeleton shared by the client and the route's `loading.tsx`. */
export function ComparisonClientSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading comparison workspace"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader loading size="sm" />
        </div>
        <div className="grid gap-3 lg:grid-cols-[1.2fr_0.8fr]">
          <SkeletonCard media={false} className="h-96 rounded-xl" />
          <SkeletonCard media={false} className="h-96 rounded-xl" />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={5} columns={4} />
        </div>
      </div>
    </div>
  )
}
