import {
  Badge,
  Card,
  CardContent,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { GenericBody } from '../generic'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'
import {
  CompareRunsBaselineDeltaArgsSchema,
  CompareRunsBaselineDeltaDataSchema,
  GetEnvironmentSummaryArgsSchema,
  GetEnvironmentSummaryDataSchema,
  ListEnvironmentsArgsSchema,
  ListEnvironmentsDataSchema,
  ListSimulationRunsArgsSchema,
  ListSimulationRunsDataSchema,
  ListStudyReferencesArgsSchema,
  ListStudyReferencesDataSchema,
} from './schemas'

const KPI_LABELS: Readonly<Record<string, { label: string; unit: string }>> = {
  total_cost_eur: { label: 'Total cost', unit: 'EUR' },
  grid_import_kwh: { label: 'Grid import', unit: 'kWh' },
  grid_export_kwh: { label: 'Grid export', unit: 'kWh' },
  self_consumption_pct: { label: 'Self-consumption', unit: '%' },
  self_sufficiency_pct: { label: 'Self-sufficiency', unit: '%' },
  peak_import_kw: { label: 'Peak import', unit: 'kW' },
  co2_kg: { label: 'CO2 emissions', unit: 'kg' },
  avoided_cost_eur: { label: 'Avoided cost', unit: 'EUR' },
  market_revenue_eur: { label: 'Market revenue', unit: 'EUR' },
}

function formatNum(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: digits,
  })
}

function formatSigned(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${formatNum(value, digits)}`
}

function formatMetricName(key: string): { label: string; unit: string } {
  const known = KPI_LABELS[key]
  if (known) return known
  return { label: key.replace(/_/g, ' '), unit: '' }
}

function readNumericKpi(
  kpis: Record<string, unknown> | null | undefined,
  key: string,
): number | null {
  if (!kpis) return null
  const val = kpis[key]
  return typeof val === 'number' && Number.isFinite(val) ? val : null
}

// ── 1. list_environments ──────────────────────────────────────────────────────

function ListEnvironmentsSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = ListEnvironmentsArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? ListEnvironmentsDataSchema.safeParse(rawData) : null

  const parts = [
    parsedData?.success
      ? `${parsedData.data.total} environment${parsedData.data.total === 1 ? '' : 's'}`
      : 'environments',
    parsedArgs.data.country ? parsedArgs.data.country.toUpperCase() : undefined,
  ].filter(Boolean)

  return <SummaryText>{parts.join(' · ')}</SummaryText>
}

function ListEnvironmentsBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = ListEnvironmentsArgsSchema.safeParse(props.args)
  const dataParsed = ListEnvironmentsDataSchema.safeParse(envelopeData(props.result))
  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const { environments, total } = dataParsed.data
  if (environments.length === 0) {
    return (
      <Text variant="small" tone="muted">
        No matching environments found.
      </Text>
    )
  }

  return (
    <div className="flex flex-col gap-2">
      <Table framed={false} scrollable={false}>
        <TableHeader>
          <TableRow>
            <TableHead>Site</TableHead>
            <TableHead>Country</TableHead>
            <TableHead>Status</TableHead>
            <TableHead numeric>Buildings</TableHead>
            <TableHead numeric>Assets</TableHead>
            <TableHead numeric>Runs</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {environments.map((env) => (
            <TableRow key={env.id}>
              <TableCell className="font-medium">
                <span>{env.name}</span>
                <Text as="span" variant="caption" mono className="ml-1.5">
                  #{env.id}
                </Text>
              </TableCell>
              <TableCell>
                <Badge size="xs" variant="neutral" mono>
                  {env.country}
                </Badge>
              </TableCell>
              <TableCell>
                <Badge size="xs" status={env.status.toLowerCase()} />
              </TableCell>
              <TableCell numeric>{env.building_count}</TableCell>
              <TableCell numeric>{env.asset_count}</TableCell>
              <TableCell numeric>{env.simulation_count}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {total > environments.length && (
        <Text variant="caption" tone="muted">
          Showing {environments.length} of {total} environments.
        </Text>
      )}
    </div>
  )
}

export const listEnvironmentsRenderer: ToolRenderer = {
  Summary: ListEnvironmentsSummary,
  Body: ListEnvironmentsBody,
}

// ── 2. get_environment_summary ────────────────────────────────────────────────

function GetEnvironmentSummarySummary({ args, result }: ToolRenderProps) {
  const parsedArgs = GetEnvironmentSummaryArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? GetEnvironmentSummaryDataSchema.safeParse(rawData) : null

  if (parsedData?.success) {
    if (!parsedData.data.found || !parsedData.data.environment) {
      return (
        <SummaryText>
          Environment #{parsedArgs.data.environment_id ?? '?'} · not found
        </SummaryText>
      )
    }
    const env = parsedData.data.environment
    return <SummaryText>{`${env.name} · ${env.country}`}</SummaryText>
  }

  return (
    <SummaryText>
      {parsedArgs.data.environment_id != null
        ? `Environment #${parsedArgs.data.environment_id}`
        : 'environment summary'}
    </SummaryText>
  )
}

function GetEnvironmentSummaryBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = GetEnvironmentSummaryArgsSchema.safeParse(props.args)
  const dataParsed = GetEnvironmentSummaryDataSchema.safeParse(envelopeData(props.result))
  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const { found, environment, assets, lecs, totals } = dataParsed.data
  if (!found || !environment) {
    return (
      <Text variant="small" tone="muted">
        Environment not found or not accessible.
      </Text>
    )
  }

  return (
    <div className="flex flex-col gap-2.5">
      <Card surface="subtle" rounded="md">
        <CardContent className="grid grid-cols-2 gap-2 p-2.5 sm:grid-cols-4">
          <div className="flex flex-col gap-0.5">
            <Text variant="caption" tone="muted">
              Buildings
            </Text>
            <Text variant="numeric" size="sm" weight="semibold">
              {totals.building_count}
            </Text>
            <Text variant="caption" tone="muted" mono>
              {formatNum(totals.total_floor_area_m2, 0)} m²
            </Text>
          </div>
          <div className="flex flex-col gap-0.5">
            <Text variant="caption" tone="muted">
              Solar PV
            </Text>
            <Text variant="numeric" size="sm" weight="semibold">
              {formatNum(totals.total_pv_kw, 1)} kW
            </Text>
          </div>
          <div className="flex flex-col gap-0.5">
            <Text variant="caption" tone="muted">
              Battery Energy
            </Text>
            <Text variant="numeric" size="sm" weight="semibold">
              {formatNum(totals.total_bess_kwh, 1)} kWh
            </Text>
          </div>
          <div className="flex flex-col gap-0.5">
            <Text variant="caption" tone="muted">
              Battery Power
            </Text>
            <Text variant="numeric" size="sm" weight="semibold">
              {formatNum(totals.total_bess_kw, 1)} kW
            </Text>
          </div>
        </CardContent>
      </Card>

      {assets.length > 0 && (
        <Table framed={false} scrollable={false}>
          <TableHeader>
            <TableRow>
              <TableHead>Asset</TableHead>
              <TableHead>Type</TableHead>
              <TableHead numeric>Capacity (kW)</TableHead>
              <TableHead numeric>Storage (kWh)</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {assets.map((asset) => (
              <TableRow key={asset.id}>
                <TableCell className="font-medium">{asset.name}</TableCell>
                <TableCell>
                  <Badge size="xs" variant="neutral" mono>
                    {asset.asset_type}
                  </Badge>
                </TableCell>
                <TableCell numeric>{formatNum(asset.capacity_kw, 1)}</TableCell>
                <TableCell numeric>{formatNum(asset.storage_kwh, 1)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {lecs.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <Text variant="eyebrow" tone="muted">
            LECs:
          </Text>
          {lecs.map((lec) => (
            <Badge key={lec.id} size="xs" variant="outline">
              {lec.name} ({formatNum(lec.transformer_capacity_kw, 0)} kW)
            </Badge>
          ))}
        </div>
      )}
    </div>
  )
}

export const getEnvironmentSummaryRenderer: ToolRenderer = {
  Summary: GetEnvironmentSummarySummary,
  Body: GetEnvironmentSummaryBody,
}

// ── 3. list_simulation_runs ───────────────────────────────────────────────────

function ListSimulationRunsSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = ListSimulationRunsArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? ListSimulationRunsDataSchema.safeParse(rawData) : null

  const parts = [
    parsedData?.success
      ? `${parsedData.data.total} simulation run${parsedData.data.total === 1 ? '' : 's'}`
      : 'simulation runs',
    parsedArgs.data.algorithm ?? undefined,
    parsedArgs.data.status ?? undefined,
  ].filter(Boolean)

  return <SummaryText>{parts.join(' · ')}</SummaryText>
}

function ListSimulationRunsBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = ListSimulationRunsArgsSchema.safeParse(props.args)
  const dataParsed = ListSimulationRunsDataSchema.safeParse(envelopeData(props.result))
  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const { simulations, total } = dataParsed.data
  if (simulations.length === 0) {
    return (
      <Text variant="small" tone="muted">
        No simulation runs matched the filter.
      </Text>
    )
  }

  return (
    <div className="flex flex-col gap-2">
      <Table framed={false} scrollable={false}>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Site / Strategy</TableHead>
            <TableHead>Algorithm</TableHead>
            <TableHead>Status</TableHead>
            <TableHead numeric>Horizon</TableHead>
            <TableHead numeric>Total cost</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {simulations.map((sim) => {
            const totalCost = readNumericKpi(sim.kpis, 'total_cost_eur')
            return (
              <TableRow key={sim.id}>
                <TableCell className="font-mono text-xs">#{sim.id}</TableCell>
                <TableCell>
                  <div className="flex flex-col">
                    <span className="font-medium">{sim.environment_name}</span>
                    <Text as="span" variant="caption" tone="muted">
                      {sim.strategy_name}
                    </Text>
                  </div>
                </TableCell>
                <TableCell>
                  <Badge size="xs" variant="neutral" mono>
                    {sim.algorithm}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Badge size="xs" status={sim.status.toLowerCase()} />
                </TableCell>
                <TableCell numeric>{sim.horizon_hours} h</TableCell>
                <TableCell numeric>
                  {totalCost != null ? `€${formatNum(totalCost, 2)}` : '—'}
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
      {total > simulations.length && (
        <Text variant="caption" tone="muted">
          Showing {simulations.length} of {total} simulation runs.
        </Text>
      )}
    </div>
  )
}

export const listSimulationRunsRenderer: ToolRenderer = {
  Summary: ListSimulationRunsSummary,
  Body: ListSimulationRunsBody,
}

// ── 4. compare_runs_baseline_delta ────────────────────────────────────────────

function CompareRunsBaselineDeltaSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = CompareRunsBaselineDeltaArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData
    ? CompareRunsBaselineDeltaDataSchema.safeParse(rawData)
    : null

  if (parsedData?.success && parsedData.data.found && parsedData.data.candidate && parsedData.data.baseline) {
    const { candidate, baseline } = parsedData.data
    return (
      <SummaryText>
        {`#${candidate.id} (${candidate.algorithm}) vs baseline #${baseline.id} (${baseline.algorithm})`}
      </SummaryText>
    )
  }

  const candId = parsedArgs.data.candidate_simulation_id
  const baseId = parsedArgs.data.baseline_simulation_id
  if (candId != null && baseId != null) {
    return <SummaryText>{`Run #${candId} vs baseline #${baseId}`}</SummaryText>
  }
  return <SummaryText>baseline-delta comparison</SummaryText>
}

function CompareRunsBaselineDeltaBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = CompareRunsBaselineDeltaArgsSchema.safeParse(props.args)
  const dataParsed = CompareRunsBaselineDeltaDataSchema.safeParse(envelopeData(props.result))
  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const data = dataParsed.data
  if (!data.found || !data.candidate || !data.baseline || !data.metrics) {
    return (
      <Text variant="small" tone="warning">
        {data.reason ?? 'Comparison unavailable for the requested simulation runs.'}
      </Text>
    )
  }

  const metricEntries = Object.entries(data.metrics)
  const objectives = data.scorecard?.objectives
    ? Object.entries(data.scorecard.objectives).filter(([, obj]) => obj.met !== null)
    : []

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge size="xs" variant="brand" mono>
          Candidate #{data.candidate.id} · {data.candidate.algorithm}
        </Badge>
        <Text as="span" variant="caption" tone="muted">
          vs
        </Text>
        <Badge size="xs" variant="neutral" mono>
          Baseline #{data.baseline.id} · {data.baseline.algorithm}
        </Badge>
        {data.same_environment === false && (
          <Badge size="xs" variant="warning">
            Different environments
          </Badge>
        )}
      </div>

      <Table framed={false} scrollable={false}>
        <TableHeader>
          <TableRow>
            <TableHead>Metric</TableHead>
            <TableHead numeric>Baseline</TableHead>
            <TableHead numeric>Candidate</TableHead>
            <TableHead numeric>Delta</TableHead>
            <TableHead numeric>Delta %</TableHead>
            <TableHead>Outcome</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {metricEntries.map(([key, entry]) => {
            const { label, unit } = formatMetricName(key)
            const badgeVariant =
              entry.improved === true
                ? 'success'
                : entry.improved === false
                  ? 'danger'
                  : 'neutral'
            const badgeLabel =
              entry.improved === true
                ? 'Improved'
                : entry.improved === false
                  ? 'Worse'
                  : 'Unchanged'

            return (
              <TableRow key={key}>
                <TableCell className="font-medium">
                  {label}
                  {unit ? (
                    <Text as="span" variant="caption" tone="muted" className="ml-1">
                      ({unit})
                    </Text>
                  ) : null}
                </TableCell>
                <TableCell numeric>{formatNum(entry.baseline, 2)}</TableCell>
                <TableCell numeric>{formatNum(entry.candidate, 2)}</TableCell>
                <TableCell numeric>{formatSigned(entry.delta, 2)}</TableCell>
                <TableCell numeric>
                  {entry.delta_pct != null ? `${formatSigned(entry.delta_pct, 1)}%` : '—'}
                </TableCell>
                <TableCell>
                  <Badge size="xs" variant={badgeVariant}>
                    {badgeLabel}
                  </Badge>
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>

      {objectives.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5" data-slot="digires-objectives">
          <Text variant="eyebrow" tone="muted">
            DigiRES targets:
          </Text>
          {objectives.map(([key, obj]) => (
            <Badge
              key={key}
              size="xs"
              variant={obj.met ? 'success' : 'warning'}
              mono
            >
              {obj.objective} {obj.metric.replace(/_/g, ' ')}:{' '}
              {obj.delta_pct != null ? `${formatSigned(obj.delta_pct, 1)}%` : '—'}
            </Badge>
          ))}
        </div>
      )}
    </div>
  )
}

export const compareRunsBaselineDeltaRenderer: ToolRenderer = {
  Summary: CompareRunsBaselineDeltaSummary,
  Body: CompareRunsBaselineDeltaBody,
}

// ── 5. list_study_references ──────────────────────────────────────────────────

function ListStudyReferencesSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = ListStudyReferencesArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? ListStudyReferencesDataSchema.safeParse(rawData) : null

  const parts = [
    parsedData?.success
      ? `${parsedData.data.total_datasets} datasets · ${parsedData.data.total_references} references`
      : 'study references',
    parsedArgs.data.query ? `"${parsedArgs.data.query}"` : undefined,
  ].filter(Boolean)

  return <SummaryText>{parts.join(' · ')}</SummaryText>
}

function ListStudyReferencesBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = ListStudyReferencesArgsSchema.safeParse(props.args)
  const dataParsed = ListStudyReferencesDataSchema.safeParse(envelopeData(props.result))
  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const { datasets, references } = dataParsed.data
  if (datasets.length === 0 && references.length === 0) {
    return (
      <Text variant="small" tone="muted">
        No datasets or references found in this workspace.
      </Text>
    )
  }

  return (
    <div className="flex flex-col gap-3">
      {datasets.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <Text as="h4" variant="eyebrow" tone="muted">
            Datasets ({datasets.length})
          </Text>
          <Table framed={false} scrollable={false}>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Format</TableHead>
                <TableHead numeric>Rows</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {datasets.map((ds) => (
                <TableRow key={ds.id}>
                  <TableCell className="font-medium">{ds.name}</TableCell>
                  <TableCell>
                    <Badge size="xs" variant="neutral" mono>
                      {ds.category}
                    </Badge>
                  </TableCell>
                  <TableCell className="font-mono text-xs">{ds.file_type}</TableCell>
                  <TableCell numeric>{formatNum(ds.row_count, 0)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {references.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <Text as="h4" variant="eyebrow" tone="muted">
            References ({references.length})
          </Text>
          <Table framed={false} scrollable={false}>
            <TableHeader>
              <TableRow>
                <TableHead>Title</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Authors</TableHead>
                <TableHead numeric>Year</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {references.map((ref) => (
                <TableRow key={ref.id}>
                  <TableCell className="font-medium">
                    <div className="flex flex-col">
                      <span>{ref.title}</span>
                      {ref.doi && (
                        <Text as="span" variant="caption" mono tone="muted">
                          DOI: {ref.doi}
                        </Text>
                      )}
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge size="xs" variant="outline" mono>
                      {ref.ref_type}
                    </Badge>
                  </TableCell>
                  <TableCell>{ref.authors ?? '—'}</TableCell>
                  <TableCell numeric>{ref.year ?? '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  )
}

export const listStudyReferencesRenderer: ToolRenderer = {
  Summary: ListStudyReferencesSummary,
  Body: ListStudyReferencesBody,
}
