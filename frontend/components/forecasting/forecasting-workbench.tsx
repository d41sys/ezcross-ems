'use client'

import { useEffect, useRef, useState } from 'react'
import NextLink from 'next/link'
import { BarChart2, Calendar, Check, ChevronDown, Database, ListPlus, Pencil, Play, RefreshCw, Trophy, X } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Collapse,
  DatePicker,
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Spinner,
  Stack,
  Switch,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  parseLocalDateString,
  toLocalDateString,
} from '@/components/ui'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { ForecastTask, ForecastType, WeatherModel } from '@/lib/api/forecast-tasks'
import { useOptionalHeaderState } from '@/components/layout/header-state'
import { DetailedAnalysisDrawer } from './detailed-analysis-drawer'
import {
  CADENCE_OPTIONS,
  COVARIATE_PROVIDERS,
  DEFAULT_FEATURE_PACKS,
  FORECAST_TYPE_LABELS,
  FORECAST_TYPE_OPTIONS,
  FORECAST_UNITS,
  WEATHER_MODELS,
  modelLabel,
} from './forecast-options'
import { ChampionLeaderboardPanel } from './champion-leaderboard-panel'
import { CovariateCrawl } from './covariate-crawl'
import { ModelConfig } from './model-config'
import { ProfilePreview } from './profile-preview'
import { LatestRunCard } from './latest-run-card'
import { ScheduleStatus } from './run-comparison'
import {
  useForecastWorkbench,
  type DataSource,
  type ExecutionMode,
} from './use-forecast-workbench'
import { FeaturePackPicker, FirstRunPicker, TimezoneSelect } from './workbench-pickers'

interface ForecastingWorkbenchProps {
  initialTask?: ForecastTask | null
  token: string
}

/**
 * Forecasting playground: configuration sections on the right, the sticky live run configuration
 * and the run comparison table on the left. Runs start in place and fill the comparison as they finish.
 */
export function ForecastingWorkbench({ initialTask, token }: ForecastingWorkbenchProps) {
  const nameRef = useRef<HTMLInputElement>(null)
  const targetRef = useRef<HTMLButtonElement>(null)
  const dataRef = useRef<HTMLDivElement>(null)

  const wb = useForecastWorkbench(initialTask, token, {
    name: nameRef,
    target: targetRef,
    data: dataRef,
  })

  // The top bar's last crumb follows the forecast name as it is typed.
  // (The context's setters change identity with every header update, so they are read through a ref.)
  const headerState = useOptionalHeaderState()
  const headerRef = useRef(headerState)
  useEffect(() => {
    headerRef.current = headerState
  })
  const title = wb.taskName.trim() || 'Untitled forecast'
  useEffect(() => {
    headerRef.current?.setHeaderState({ title })
  }, [title])
  useEffect(() => () => headerRef.current?.clearHeaderState(), [])

  const [renaming, setRenaming] = useState(false)
  function commitRename(value: string) {
    setRenaming(false)
    void wb.renameTask(value)
  }

  const typeOption = FORECAST_TYPE_OPTIONS.find((option) => option.id === wb.forecastType)
  const runNow = wb.executionMode === 'run_now'
  /** Batch entries not yet run: two or more turn the primary action into "Run batch". */
  const pendingBatch = wb.batch.filter((entry) => entry.runId == null).length
  const analyzing = wb.ingestionState === 'ingesting'
  const modelName = wb.modelInfo?.name ?? modelLabel(wb.selectedModel)
  const scheduled = runNow
    ? null
    : {
        firstRunAt: wb.firstRunInstant,
        repeatEveryDays: wb.repeatEnabled ? wb.repeatEveryDays : null,
        saved: wb.scheduleSaved,
        timeZone: wb.timezone,
      }

  return (
    <Stack gap={6}>
      <PageHeader
        back={{ href: '/forecasting', label: 'Forecasting' }}
        title={
          renaming ? (
            // The title clips its overflow (it truncates), so the focus ring is drawn inside the field.
            <Input
              ref={nameRef}
              aria-label="Forecast name"
              autoFocus
              defaultValue={wb.taskName}
              className="w-72 max-w-full text-base font-semibold focus-visible:ring-inset"
              onBlur={(e) => commitRename(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitRename(e.currentTarget.value)
                if (e.key === 'Escape') setRenaming(false)
              }}
            />
          ) : (
            title
          )
        }
        badge={
          renaming ? undefined : (
            <Button
              variant="ghost"
              size="icon"
              className="-ml-2 text-(--text-soft) hover:text-(--text-default)"
              aria-label="Rename forecast"
              title="Rename"
              onClick={() => setRenaming(true)}
            >
              <Pencil className="size-4" aria-hidden="true" />
            </Button>
          )
        }
        description="Profile history, pick a model, run it and compare the runs side by side."
        actions={
          wb.taskId ? (
            <Button asChild variant="outline" size="sm">
              <NextLink href={`/dashboard/forecasting-leaderboard?taskId=${wb.taskId}`}>
                <Trophy className="size-3.5" aria-hidden="true" />
                Champion leaderboard
              </NextLink>
            </Button>
          ) : undefined
        }
      />
      {wb.typeResetNotice && (
        <Alert
          variant="warning"
          size="compact"
          role="status"
          description={wb.typeResetNotice}
          dismissible
          onDismiss={wb.dismissTypeResetNotice}
        />
      )}

      {/* Two-column workbench layout: sticky run rail on the left, configuration sections on the right */}
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        {/* ── LEFT RAIL: Live run configuration ─────────────────────────────── */}
        <aside className="min-w-0 space-y-4 self-start lg:sticky lg:top-6 lg:col-span-4">
          <Card as="section">
            <CardHeader
              action={
                <Badge status={runNow ? 'queued' : 'scheduled'} size="sm">
                  {runNow ? 'Run now' : 'Scheduled'}
                </Badge>
              }
            >
              <CardTitle>Live run configuration</CardTitle>
              <CardDescription>{wb.taskName || 'Untitled forecast'}</CardDescription>
            </CardHeader>

            <CardContent>
              <Stack gap={4}>
                <SummaryGroup
                  title="1. Forecast"
                  rows={[
                    ['Type', FORECAST_TYPE_LABELS[wb.forecastType]],
                    ['Target', wb.targetColumn || 'Not mapped', true],
                  ]}
                />
                <Separator />
                <SummaryGroup
                  title="2. Data"
                  rows={[
                    [
                      'Source',
                      wb.sourceTab === 'api' ? 'IoE API' : (wb.selectedDataset?.name ?? 'Workspace dataset'),
                    ],
                    ['Resolution', wb.edaProfile?.resolution || 'Not profiled', true],
                    ['Span', wb.edaProfile?.duration || '—', true],
                    ['Covariates', wb.useMultivariate ? `${wb.selectedCovariates.length} features` : 'Disabled'],
                  ]}
                />
                <Separator />
                <SummaryGroup
                  title="3. Model"
                  rows={[
                    ['Model', modelName],
                    ...(wb.selectedModel === 'tide' && wb.lookbackDays != null
                      ? ([['Lookback', `${wb.lookbackDays * 24} h`, true]] as SummaryRow[])
                      : []),
                    ...(wb.selectedModel === 'auto' ? ([['Candidates', `${wb.autoCandidates.length} · best RMSE`, true]] as SummaryRow[]) : []),
                    ['Test range', wb.testStart && wb.testEnd ? `${wb.testStart} → ${wb.testEnd}` : '—', true],
                    ['Horizon', `${wb.horizonHours}h`, true],
                  ]}
                />
                <Separator />
                {/* Execution policy. Collapses sit outside gap stacks so a closed panel leaves no stray gap. */}
                <div>
                <Stack gap={2}>
                  <Text variant="eyebrow">4. Execution policy</Text>
                  <ToggleGroup
                    type="single"
                    size="sm"
                    value={wb.executionMode}
                    onValueChange={(val) => val && wb.setExecutionMode(val as ExecutionMode)}
                    aria-label="Execution policy"
                    className="grid w-full grid-cols-2"
                  >
                    <ToggleGroupItem value="run_now">Run now</ToggleGroupItem>
                    <ToggleGroupItem value="schedule">Schedule</ToggleGroupItem>
                  </ToggleGroup>
                </Stack>
                <Collapse open={!runNow} className="-mx-1" innerClassName="px-1">
                  <Stack gap={3} className="pt-3 pb-1">
                    <FirstRunPicker value={wb.firstRunAt} onChange={wb.setFirstRunAt} />
                    <TimezoneSelect value={wb.timezone} onChange={wb.setTimezone} />
                    <div>
                      <Switch
                        label="Repeat recurringly"
                        checked={wb.repeatEnabled}
                        onCheckedChange={wb.setRepeatEnabled}
                      />
                      <Collapse open={wb.repeatEnabled} className="-mx-1" innerClassName="px-1">
                        <Field className="pt-3 pb-1">
                          <FieldLabel htmlFor="cadence">Cadence</FieldLabel>
                          <Select
                            value={String(wb.repeatEveryDays)}
                            onValueChange={(v) => wb.setRepeatEveryDays(Number(v))}
                          >
                            <SelectTrigger id="cadence">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {CADENCE_OPTIONS.map((opt) => (
                                <SelectItem key={opt.days} value={String(opt.days)}>
                                  {opt.label}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </Field>
                      </Collapse>
                    </div>
                  </Stack>
                </Collapse>
                </div>

                <Separator />
                <div>
                {/* Beside the button: the rail is sticky, so a blocked run always shows why. */}
                {wb.formError && <Alert variant="danger" size="compact" role="alert" className="mb-3" description={wb.formError} />}
                {/* Saved configurations: each runs on its own and lands in Compare runs under its run ID. */}
                {runNow && wb.batch.length > 0 && (
                  <Stack gap={1.5} className="mb-3" aria-label="Batch">
                    <Stack direction="row" justify="between" gap={2}>
                      <Text variant="eyebrow">Batch · {wb.batch.length}</Text>
                      <Text variant="eyebrow">Run ID</Text>
                    </Stack>
                    {wb.batch.map((entry, index) => (
                      <Stack key={entry.id} direction="row" align="center" justify="between" gap={2}>
                        <Text size="xs" tone="soft" truncate title={entry.label} className="min-w-0 flex-1">
                          <Text as="span" tone="muted" className="tabular-nums">{index + 1}.</Text> {entry.label}
                        </Text>
                        <Text size="xs" mono weight="medium" tone={entry.runId == null ? 'muted' : 'default'} className="shrink-0">
                          {entry.runId == null ? '—' : `#${entry.runId}`}
                        </Text>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="size-7 shrink-0"
                          aria-label={`Remove configuration ${index + 1} from the batch`}
                          disabled={wb.isSubmitting}
                          onClick={() => wb.removeFromBatch(entry.id)}
                        >
                          <X className="size-3.5" aria-hidden="true" />
                        </Button>
                      </Stack>
                    ))}
                  </Stack>
                )}
                <div className={cn('flex flex-wrap gap-2', !runNow && 'block')}>
                  {runNow && (
                    <Button variant="outline" className="gap-2" disabled={wb.isSubmitting} onClick={wb.addToBatch}>
                      <ListPlus className="size-4" aria-hidden="true" />
                      Save to batch
                    </Button>
                  )}
                  <Button
                    className="flex-1 gap-2"
                    loading={wb.isSubmitting}
                    disabled={wb.isSubmitting}
                    onClick={wb.handlePrimarySubmit}
                  >
                    {!wb.isSubmitting &&
                      (runNow ? (
                        <Play className="size-4" aria-hidden="true" />
                      ) : (
                        <Calendar className="size-4" aria-hidden="true" />
                      ))}
                    {wb.batchProgress
                      ? `Running ${wb.batchProgress.done}/${wb.batchProgress.total}`
                      : !runNow
                        ? 'Save schedule'
                        : pendingBatch > 1
                          ? `Run batch (${pendingBatch})`
                          : 'Run forecast'}
                  </Button>
                </div>
                {/* A saved schedule stays visible (and cancellable) without opening the run comparison. */}
                {scheduled && wb.hasSavedSchedule && (
                  <ScheduleStatus
                    scheduled={scheduled}
                    onCancel={wb.cancelSchedule}
                    cancelling={wb.cancellingSchedule}
                    className="pt-3"
                  />
                )}
                </div>
              </Stack>
            </CardContent>
          </Card>
        </aside>

        {/* ── RIGHT COLUMN: Configuration sections ──────────────────────────── */}
        <div className="min-w-0 space-y-4 lg:col-span-8">
          {/* SECTION 1: Forecast type and historical data */}
          <Card as="section" ref={dataRef}>
            <CardHeader>
              <CardTitle>1. Historical data</CardTitle>
              <CardDescription>
                What to forecast, from your live IoE gateway or an uploaded CSV dataset.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Stack gap={4}>
                {/* What to forecast and where its history comes from, on one line. */}
                <div className="flex flex-wrap items-end gap-3">
                  <Field className="w-full sm:w-60">
                    <FieldLabel htmlFor="fc-type">Forecast type</FieldLabel>
                    <Select value={wb.forecastType} onValueChange={(val) => wb.handleTypeChange(val as ForecastType)}>
                      <SelectTrigger id="fc-type" title={typeOption?.description}>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {FORECAST_TYPE_OPTIONS.map((opt) => (
                          <SelectItem key={opt.id} value={opt.id}>
                            {opt.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </Field>
                  <Field className="w-auto">
                    <FieldLabel id="source-label">Source</FieldLabel>
                    <ToggleGroup
                      type="single"
                      value={wb.sourceTab}
                      onValueChange={(value) => value && wb.setSourceTab(value as DataSource)}
                      aria-label="Historical data source"
                    >
                      <ToggleGroupItem value="api">Connect API</ToggleGroupItem>
                      <ToggleGroupItem value="upload">Upload CSV</ToggleGroupItem>
                    </ToggleGroup>
                  </Field>
                </div>

                <div>
                <Collapse open={wb.sourceTab === 'api'} innerClassName="-m-1 p-1">
                  <Stack gap={4}>
                    <Stack columns={{ base: 1, sm: 2 }} gap={4}>
                      <Input label="Provider" value="ioe" disabled />
                      <Input
                        id="api-endpoint"
                        label="Entity endpoint / Collection"
                        value={wb.apiEndpoint}
                        onChange={(e) => wb.setApiEndpoint(e.target.value)}
                        placeholder="urn:ngsi-ld:Building:001"
                      />
                    </Stack>
                    <Stack columns={{ base: 1, sm: 2 }} gap={4}>
                      <Field>
                        <FieldLabel htmlFor="start-date">Start date</FieldLabel>
                        <DatePicker
                          id="start-date"
                          value={parseLocalDateString(wb.startDate)}
                          onChange={(date) => date && wb.setStartDate(toLocalDateString(date))}
                        />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="end-date">End date</FieldLabel>
                        <DatePicker
                          id="end-date"
                          value={parseLocalDateString(wb.endDate)}
                          onChange={(date) => date && wb.setEndDate(toLocalDateString(date))}
                        />
                        {wb.derivedDurationDays != null && (
                          <FieldDescription>
                            Derived span: <Text as="span" tone="default" className="tabular-nums">{wb.derivedDurationDays} day{wb.derivedDurationDays === 1 ? '' : 's'}</Text>
                          </FieldDescription>
                        )}
                      </Field>
                    </Stack>
                    <Button onClick={wb.handleCrawlHistorical} disabled={analyzing} className="self-start">
                      <Database className="size-4" aria-hidden="true" />
                      Crawl historical data
                    </Button>
                  </Stack>
                </Collapse>
                <Collapse open={wb.sourceTab !== 'api'} innerClassName="-m-1 p-1">
                  <Stack gap={4}>
                    <Field>
                      <FieldLabel htmlFor="dataset-select">Workspace dataset</FieldLabel>
                      <Select
                        value={wb.selectedDatasetId ? String(wb.selectedDatasetId) : ''}
                        onValueChange={(val) => wb.setSelectedDatasetId(Number(val))}
                      >
                        <SelectTrigger id="dataset-select">
                          <SelectValue placeholder="Choose a workspace dataset…" />
                        </SelectTrigger>
                        <SelectContent>
                          {wb.availableDatasets.map((d) => (
                            <SelectItem key={d.id} value={String(d.id)}>
                              {d.name} ({d.category})
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {wb.datasetsFailed ? (
                        <FieldError>The datasets could not be loaded. Reload the page to try again.</FieldError>
                      ) : !wb.datasetsLoading && wb.availableDatasets.length === 0 ? (
                        <FieldDescription>
                          No datasets in this workspace yet. Upload one from the workspace datasets view.
                        </FieldDescription>
                      ) : null}
                    </Field>
                    <Button
                      onClick={wb.handleProfileDataset}
                      disabled={!wb.selectedDatasetId || analyzing}
                      className="self-start"
                    >
                      <BarChart2 className="size-4" aria-hidden="true" />
                      Profile selected dataset
                    </Button>
                  </Stack>
                </Collapse>
                </div>

                {/* Profiling progress, then what was found; the profile card fills in when it finishes. */}
                <Collapse open={analyzing || (wb.ingestionState === 'profiled' && wb.edaProfile != null)} className="-mt-4" innerClassName="pt-4">
                  {analyzing ? (
                    <div role="status" aria-live="polite" className="flex items-center gap-4">
                      <Spinner variant="matrix" size="md" ariaLabel="Analyzing dataset" />
                      <Stack gap={0.5}>
                        <Text size="sm" weight="medium">
                          Analyzing {wb.sourceTab === 'api' ? 'the IoE history' : (wb.selectedDataset?.name ?? 'the dataset')}…
                        </Text>
                        <Text size="xs" tone="muted">
                          Detecting the timestamp and target, checking gaps, outliers and seasonality.
                        </Text>
                      </Stack>
                    </div>
                  ) : wb.edaProfile ? (
                    <Stack direction="row" align="center" gap={2} role="status">
                      <Check className="size-4 text-(--success-foreground)" aria-hidden="true" />
                      <Text size="sm">
                        Profiled {formatNumber(wb.edaProfile.row_count)} rows · {wb.edaProfile.resolution} · {wb.edaProfile.duration}
                      </Text>
                    </Stack>
                  ) : null}
                </Collapse>

                {wb.ingestError && (
                  <Alert variant="danger" size="compact" role="alert" description={wb.ingestError} />
                )}
              </Stack>
            </CardContent>
          </Card>

          {/* SECTION 2: Data profile, target and test range */}
          <Card as="section">
            <CardHeader>
              <CardTitle>2. Data profile and test range</CardTitle>
              <CardDescription>
                The profiled series with its training year highlighted, the column to forecast and the days it is tested on.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <ProfilePreview
                profile={wb.edaProfile}
                taskId={wb.taskId}
                token={token}
                unit={FORECAST_UNITS[wb.forecastType]}
                analyzing={analyzing}
                reprofiling={wb.reprofiling}
                targetColumn={wb.targetColumn}
                targetOptions={wb.targetOptions}
                onTargetChange={wb.changeTarget}
                targetRef={targetRef}
                targetError={wb.invalidField === 'target' ? 'Pick the column to forecast.' : undefined}
                onOpenAnalysis={() => wb.setDrawerOpen(true)}
                testStart={wb.testStart}
                testEnd={wb.testEnd}
                onTestRangeChange={wb.setTestRange}
                trainingPeriod={
                  wb.modelInfo?.training_period ? { ...wb.modelInfo.training_period, modelName: wb.modelInfo.name } : null
                }
                lookbackDays={
                  wb.selectedModel === 'tide' && wb.modelInfo?.lookback
                    ? (wb.lookbackDays ?? wb.modelInfo.lookback.default_days ?? wb.modelInfo.lookback.min_days)
                    : null
                }
              />
            </CardContent>
          </Card>

          {/* SECTION 3: Model configuration */}
          <Card as="section">
            <CardHeader>
              <CardTitle>3. Model configuration</CardTitle>
              <CardDescription>
                Standard picks the model and how it is validated; Advanced tunes the chosen model.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <ModelConfig
                catalog={wb.catalog}
                catalogError={wb.catalogError}
                selectedModel={wb.selectedModel}
                setSelectedModel={wb.setSelectedModel}
                modelInfo={wb.modelInfo}
                modelParams={wb.modelParams}
                setModelParam={wb.setModelParam}
                lookbackDays={wb.lookbackDays}
                setLookbackDays={wb.setLookbackDays}
                autoCandidates={wb.autoCandidates}
                setAutoCandidates={wb.setAutoCandidates}
                horizonHours={wb.horizonHours}
                setHorizonHours={wb.setHorizonHours}
                rollingBacktestWindows={wb.rollingBacktestWindows}
                setRollingBacktestWindows={wb.setRollingBacktestWindows}
                rollingStride={wb.rollingStride}
                setRollingStride={wb.setRollingStride}
              />
            </CardContent>
          </Card>

          {/* SECTION 4: Optional multivariate covariates */}
          <Card as="section">
            <CardHeader
              action={
                <Switch
                  id="mv-switch"
                  label="Use multivariate"
                  checked={wb.useMultivariate}
                  onCheckedChange={wb.setUseMultivariate}
                />
              }
            >
              <CardTitle>4. Optional multivariate covariates</CardTitle>
              <CardDescription>
                Pick where covariates come from, then the features: dataset columns (In file) or a crawled weather
                forecast, plus seasonal and lag features.
              </CardDescription>
            </CardHeader>
            <Collapse open={wb.useMultivariate}>
              <CardContent>
                <Stack gap={4}>
                  {/* Step 1: where the covariates come from: the dataset itself, or a crawled weather forecast. */}
                  <div
                    className={cn(
                      'grid grid-cols-1 items-end gap-4',
                      wb.fileColumns ? 'sm:grid-cols-2' : 'sm:grid-cols-[1fr_1fr_auto]',
                    )}
                  >
                    <Field>
                      <FieldLabel htmlFor="cov-provider">Covariate provider</FieldLabel>
                      <Select value={wb.covariateProvider} onValueChange={wb.setCovariateProvider}>
                        <SelectTrigger id="cov-provider">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {COVARIATE_PROVIDERS.map((provider) => (
                            <SelectItem key={provider.id} value={provider.id}>
                              {provider.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </Field>
                    {!wb.fileColumns && (
                      <>
                        <Field>
                          <FieldLabel htmlFor="cov-model">Weather model</FieldLabel>
                          <Select value={wb.weatherModel} onValueChange={(v) => wb.setWeatherModel(v as WeatherModel)}>
                            <SelectTrigger id="cov-model">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {WEATHER_MODELS.map((model) => (
                                <SelectItem key={model.id} value={model.id} title={model.description}>
                                  {model.label}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </Field>
                        <Button onClick={wb.handleCrawlCovariates} disabled={wb.taskId == null || wb.crawl?.status === 'crawling'}>
                          <RefreshCw className="size-4" aria-hidden="true" />
                          {wb.crawl ? 'Crawl again' : 'Crawl forecast data'}
                        </Button>
                      </>
                    )}
                  </div>

                  {/* Step 2 (crawl provider): the crawl itself, folding to one line when it is done. */}
                  {!wb.fileColumns && wb.crawl && <CovariateCrawl crawl={wb.crawl} />}

                  {/* Step 3: pick features. "In file" lists them straight away; a crawl provider after its crawl. */}
                  <Collapse open={wb.fileColumns != null || wb.crawledWeather.length > 0} className="-mt-4" innerClassName="pt-4">
                    <FeaturePackSection
                      // Remounts per provider: "In file" opens with every column listed, a crawl opens collapsed.
                      key={wb.fileColumns ? 'file' : 'crawl'}
                      forecastType={wb.forecastType}
                      selected={wb.selectedCovariates}
                      onChange={wb.setSelectedCovariates}
                      crawledWeather={wb.crawledWeather}
                      seasonal={wb.seasonalFeatures}
                      onSeasonalChange={wb.setSeasonalFeatures}
                      onApplyRecommended={wb.applyRecommendedPack}
                      recommended={wb.modelInputs.length > 0 ? wb.modelInputs : DEFAULT_FEATURE_PACKS[wb.forecastType]}
                      fileColumns={wb.fileColumns}
                    />
                  </Collapse>
                </Stack>
              </CardContent>
            </Collapse>
          </Card>

        </div>
      </div>

      {/* SECTION 5: Latest result, full width (results, not configuration); rows and comparison in side panels */}
      <LatestRunCard
        token={token}
        unit={FORECAST_UNITS[wb.forecastType]}
        taskId={wb.taskId}
        runs={wb.runs}
        runsFailed={wb.runsFailed}
        forecastType={wb.forecastType}
        scheduled={scheduled}
        onCancelSchedule={wb.cancelSchedule}
        cancellingSchedule={wb.cancellingSchedule}
        hasSavedSchedule={wb.hasSavedSchedule}
        onDeleteRun={wb.deleteRun}
      />

      {wb.taskId != null && (
        <ChampionLeaderboardPanel taskId={wb.taskId} token={token} compact />
      )}

      <DetailedAnalysisDrawer
        open={wb.drawerOpen}
        onOpenChange={wb.setDrawerOpen}
        profile={wb.edaProfile}
        targetColumn={wb.targetColumn}
        unit={FORECAST_UNITS[wb.forecastType]}
      />
    </Stack>
  )
}

type SummaryRow = [label: string, value: string, mono?: boolean]

function SummaryGroup({ title, rows }: { title: string; rows: SummaryRow[] }) {
  return (
    <Stack gap={1.5}>
      <Text variant="eyebrow">{title}</Text>
      {rows.map(([label, value, mono]) => (
        <Stack key={label} direction="row" justify="between" gap={3}>
          <Text size="xs" tone="soft">{label}</Text>
          <Text size="xs" weight="medium" truncate className={cn('text-right', mono && 'tabular-nums')}>
            {value}
          </Text>
        </Stack>
      ))}
    </Stack>
  )
}

/**
 * The feature pack as a disclosure card: open for "In file" (every column is listed straight away), collapsed
 * after a crawl. Its open state lives here, not in the workbench: toggling it must not re-render the whole
 * page (charts included), or the main thread is busy for the whole height transition and the panel appears
 * to jump open.
 */
function FeaturePackSection({
  forecastType,
  selected,
  onChange,
  crawledWeather,
  seasonal,
  onSeasonalChange,
  onApplyRecommended,
  recommended,
  fileColumns,
}: {
  forecastType: ForecastType
  selected: string[]
  onChange: (next: string[]) => void
  crawledWeather: string[]
  seasonal: boolean
  onSeasonalChange: (on: boolean) => void
  onApplyRecommended: () => void
  /** A pretrained model's trained inputs, else the type's pack. */
  recommended: string[]
  fileColumns: string[] | null
}) {
  const [open, setOpen] = useState(fileColumns != null)
  return (
    <div role="group" className="overflow-hidden border-y border-(--border-subtle)" aria-label="Feature pack">
      <div className="flex items-center gap-3 pr-3 transition-colors hover:bg-(--interactive-ghost-hover)">
        <Button
          type="button"
          variant="bare"
          size="bare"
          className="flex min-w-0 flex-1 items-center justify-start gap-3 px-4 py-3 text-left active:scale-100"
          aria-expanded={open}
          aria-controls="feature-pack"
          onClick={() => setOpen((v) => !v)}
        >
          <ChevronDown
            className={cn('size-4 shrink-0 text-(--text-muted) transition-transform duration-200', open && 'rotate-180')}
            aria-hidden="true"
          />
          <Stack gap={0.5} className="min-w-0">
            <Text as="span" size="sm" weight="medium" leading="snug">
              Feature pack for {FORECAST_TYPE_LABELS[forecastType]}
            </Text>
            <Text as="span" size="xs" tone="muted" weight="normal">
              <Text as="span" tone="default" className="tabular-nums">{selected.length}</Text> selected · recommended features are marked
            </Text>
          </Stack>
        </Button>
        <Button variant="ghost" size="sm" onClick={onApplyRecommended}>
          Apply recommended pack
        </Button>
      </div>
      <Collapse open={open} id="feature-pack">
        <div className="border-t border-(--border-subtle) p-4">
          <FeaturePackPicker
            selected={selected}
            recommended={recommended}
            onChange={onChange}
            crawledWeather={crawledWeather}
            seasonal={seasonal}
            onSeasonalChange={onSeasonalChange}
            fileColumns={fileColumns}
          />
        </div>
      </Collapse>
    </div>
  )
}
