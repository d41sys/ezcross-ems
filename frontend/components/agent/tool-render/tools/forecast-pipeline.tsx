import type { ReactNode } from 'react'
import { z } from 'zod'
import { Alert, Badge, BarList, CardStat, Link, TickRuler, Text } from '@/components/ui'
import { formatNumber } from '@/lib/formatters'
import { GenericBody } from '../generic'
import { TOOL_OUTCOMES, safeStringify, toolOutcome } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'

/**
 * Card for the harness tool `forecast_pipeline` (harness/packages/ezc-harness/src/ems/forecast-tools.ts).
 * The harness flattens the backend's baseline comparison into `data`; `data.verdict` is the single
 * source for the verdict and is never recomputed here, so the card shows the numbers the answer cites.
 * The envelope carries aggregates only, so the series is reached through a link to the run page.
 * Shapes are pinned by harness/packages/ezc-harness/test/fixtures/pipeline-envelopes.json.
 */

const Count = z.number().int().nonnegative()
const Num = z.number().finite()

const PipelineArgsSchema = z.object({
  task_id: z.number().int(),
  milestone: z.enum(['M1', 'M2', 'M3']).optional(),
  acknowledged: z.array(z.string()).optional(),
})

const IssueSchema = z.object({
  id: z.string(),
  severity: z.enum(['block', 'confirm', 'info']),
  message: z.string(),
  source: z.string(),
})

const PipelineDataSchema = z
  .object({
    stage: z.string().optional(),
    task_id: z.number().int().optional(),
    action_taken: z.boolean().optional(),
    experiment_id: z.number().int().optional(),
    /** Run status on a run/wait result; the HTTP status on `not_found` and `refused`. */
    status: z.union([z.string(), z.number()]).optional(),
    detail: z.unknown().optional(),
    requested_model: z.string().optional(),
    model_used: z.string().optional(),
    fallback_reason: z.string().nullish(),
    metrics: z.record(z.string(), Num).nullish(),
    horizon_hours: Num.optional(),
    test_range: z.string().nullish(),
    error: z.string().nullish(),
    reason: z.enum(['timeout', 'queued_too_long', 'aborted', 'error']).optional(),
    verdict: z.enum(['better', 'worse', 'not_significant', 'no_baseline']).optional(),
    baseline_column: z.string().nullish(),
    scored_rows: Count.optional(),
    model_mae: Num.optional(),
    baseline_mae: Num.optional(),
    mae_delta: Num.optional(),
    mae_delta_pct: Num.optional(),
    mae_delta_ci95_low: Num.optional(),
    mae_delta_ci95_high: Num.optional(),
    mae_delta_ci_level_pct: Num.optional(),
    issues: z.array(IssueSchema).optional(),
    info: z.array(IssueSchema).optional(),
  })
  .passthrough()

const PipelineEnvelopeSchema = z.object({
  outcome: z.enum(TOOL_OUTCOMES),
  data: PipelineDataSchema,
  units: z.record(z.string(), z.string()).optional(),
  hint: z.string().optional(),
})

type PipelineData = z.infer<typeof PipelineDataSchema>
type PipelineEnvelope = z.infer<typeof PipelineEnvelopeSchema>
type Issue = z.infer<typeof IssueSchema>

/** The backend does not report the target's unit, so the harness labels the numbers with this placeholder. */
const PLACEHOLDER_UNIT = 'target unit'

const VERDICT_BADGE = {
  better: { variant: 'success', label: 'Better than Nominatie' },
  no_baseline: { variant: 'neutral', label: 'No Nominatie baseline' },
  not_significant: { variant: 'warning', label: 'Not significant' },
  worse: { variant: 'danger', label: 'Worse than Nominatie' },
} as const

const DELTA_TONE = { better: 'success', not_significant: 'warning', worse: 'danger' } as const

const FAILED_TITLE = {
  timeout: 'Still running when the pipeline stopped waiting',
  queued_too_long: 'No worker picked it up',
  aborted: 'Aborted while waiting',
  error: 'Polling failed',
} as const

function signed(value: number): string {
  return `${value > 0 ? '+' : ''}${formatNumber(value, 2)}`
}

function PipelineSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = PipelineArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />
  const envelope = result ? PipelineEnvelopeSchema.safeParse(result.details) : null
  const data = envelope?.success ? envelope.data.data : undefined
  const model = data?.model_used
    ? data.requested_model && data.requested_model !== data.model_used
      ? `${data.requested_model} → ${data.model_used}${data.fallback_reason ? ' (fallback)' : ''}`
      : data.model_used
    : undefined
  const parts = [`task #${parsedArgs.data.task_id}`, parsedArgs.data.milestone, model]
  return <SummaryText>{parts.filter(Boolean).join(' · ')}</SummaryText>
}

function IssueList({ issues }: { issues: readonly Issue[] }) {
  return (
    <ul className="flex flex-col gap-2" data-slot="pipeline-issues">
      {issues.map(issue => (
        <li key={issue.id} className="flex min-w-0 flex-col gap-0.5">
          <span className="flex items-center gap-1.5">
            <Badge size="sm" variant={issue.severity === 'block' ? 'danger' : 'warning'}>
              {issue.severity}
            </Badge>
            <Text as="span" size="xs" mono tone="muted" truncate>
              {issue.id}
            </Text>
          </span>
          <Text variant="caption" leading="relaxed">
            {issue.message}
          </Text>
          <Text as="span" size="xs" mono tone="muted" className="break-all">
            {issue.source}
          </Text>
        </li>
      ))}
    </ul>
  )
}

function Blocked({ issues }: { issues: readonly Issue[] }) {
  const hasBlock = issues.some(issue => issue.severity === 'block')
  const hasConfirm = issues.some(issue => issue.severity === 'confirm')
  return (
    <Alert role="status" variant="warning" size="compact" title="Nothing was started">
      <div className="flex flex-col gap-2">
        {issues.length > 0 && <IssueList issues={issues} />}
        {hasBlock && <Text variant="caption">Fix the block issues in the task, then run again.</Text>}
        {hasConfirm && <Text variant="caption">Confirm issues need your OK; the agent asks you before it runs.</Text>}
      </div>
    </Alert>
  )
}

function Refused({ data }: { data: PipelineData }) {
  const detail = data.detail === undefined || data.detail === null ? '' : safeStringify(data.detail, 600)
  return (
    <Alert
      role="status"
      variant="warning"
      size="compact"
      title={typeof data.status === 'number' ? `Request refused (HTTP ${data.status})` : 'Request refused'}
    >
      <div className="flex flex-col gap-1.5">
        {detail && (
          <Text size="xs" mono className="whitespace-pre-wrap break-words">
            {detail}
          </Text>
        )}
        <Text variant="caption">Not retried unchanged.</Text>
      </div>
    </Alert>
  )
}

function failedTitle(data: PipelineData): string {
  if (data.reason) return FAILED_TITLE[data.reason]
  if (data.stage === 'run') return data.status === 'cancelled' ? 'Run cancelled' : 'Run failed'
  return 'Pipeline failed'
}

function Failed({ data }: { data: PipelineData }) {
  const started =
    data.action_taken === true
      ? data.experiment_id === undefined
        ? 'A run was started.'
        : `Run #${data.experiment_id} was started${data.stage === 'wait' ? ' and continues on the server.' : '.'}`
      : null
  return (
    <Alert role="status" variant="danger" size="compact" title={failedTitle(data)}>
      <div className="flex flex-col gap-1.5">
        {data.error && (
          <Text size="xs" mono className="whitespace-pre-wrap break-words">
            {data.error}
          </Text>
        )}
        {started && <Text variant="caption">{started}</Text>}
      </div>
    </Alert>
  )
}

function DeltaRuler({ data, format }: { data: PipelineData; format: (value: number) => string }) {
  const { mae_delta: delta, mae_delta_ci95_low: low, mae_delta_ci95_high: high } = data
  if (delta === undefined || low === undefined || high === undefined) return null
  const lo = Math.min(low, 0, delta)
  const hi = Math.max(high, 0, delta)
  const pad = (hi - lo || 1) * 0.1
  const level = data.mae_delta_ci_level_pct ?? 95
  return (
    <TickRuler
      range={[lo - pad, hi + pad]}
      highlightRange={[low, high]}
      markers={[
        { value: 0, label: 'Nominatie', tone: 'neutral' },
        { value: delta, label: 'Model' },
      ]}
      tickFormatter={value => formatNumber(value, hi - lo >= 20 ? 0 : 2)}
      caption={`ΔMAE vs Nominatie (${level} % CI)`}
      valueLabel={`${signed(delta)} [${format(low)}, ${format(high)}]`}
    />
  )
}

function Result({ data, units }: { data: PipelineData; units: PipelineEnvelope['units'] }) {
  const verdict = data.verdict
  const unit = units?.model_mae && units.model_mae !== PLACEHOLDER_UNIT ? units.model_mae : undefined
  const format = (value: number) => `${formatNumber(value, 2)}${unit ? ` ${unit}` : ''}`
  const modelMae = data.model_mae ?? data.metrics?.mae
  const rmse = data.metrics?.rmse
  const pair = modelMae !== undefined && data.baseline_mae !== undefined ? { model: modelMae, baseline: data.baseline_mae } : null
  const stats: ReactNode[] = []
  if (!pair && modelMae !== undefined) stats.push(<CardStat key="mae" label="Model MAE" value={format(modelMae)} />)
  if (!pair && data.baseline_mae !== undefined) stats.push(<CardStat key="base" label="Nominatie MAE" value={format(data.baseline_mae)} />)
  if (data.mae_delta !== undefined) {
    const delta = data.mae_delta
    const tone = verdict && verdict !== 'no_baseline' ? DELTA_TONE[verdict] : 'default'
    stats.push(<CardStat key="delta" label="ΔMAE" value={`${delta > 0 ? '+' : ''}${format(delta)}`} tone={tone} />)
    // Relative change comes from the tool; the card never derives it.
    if (data.mae_delta_pct !== undefined) {
      const pct = data.mae_delta_pct
      stats.push(<CardStat key="delta-pct" label="MAE change" value={`${pct > 0 ? '+' : ''}${formatNumber(pct, 1)} %`} tone={tone} />)
    }
  }
  if (rmse !== undefined) stats.push(<CardStat key="rmse" label="Model RMSE" value={format(rmse)} />)
  const meta = [
    data.scored_rows !== undefined && `${formatNumber(data.scored_rows)} scored rows`,
    data.horizon_hours !== undefined && `${data.horizon_hours} h horizon`,
    data.test_range && `test ${data.test_range}`,
    data.model_used,
  ].filter(Boolean)
  const verdictNote =
    verdict === 'no_baseline'
      ? 'Cannot claim it beats the Nominatie.'
      : verdict === 'not_significant'
        ? 'The interval includes 0.'
        : null
  return (
    <>
      {verdict && (
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={VERDICT_BADGE[verdict].variant} data-slot="pipeline-verdict">
            {VERDICT_BADGE[verdict].label}
          </Badge>
          {verdictNote && <Text variant="caption">{verdictNote}</Text>}
        </div>
      )}
      {pair && (
        <BarList
          caption="MAE, lower is better"
          data={[
            { name: 'Model', value: pair.model, highlighted: true },
            { name: 'Nominatie', value: pair.baseline },
          ]}
          max={Math.max(pair.model, pair.baseline)}
          valueFormatter={format}
        />
      )}
      {stats.length > 0 && <div className="grid grid-cols-2 gap-3">{stats}</div>}
      {verdict !== 'no_baseline' && <DeltaRuler data={data} format={format} />}
      {meta.length > 0 && (
        <Text variant="caption" tone="muted" mono>
          {meta.join(' · ')}
        </Text>
      )}
      {(pair || stats.length > 0) && !unit && (
        <Text variant="caption" tone="soft">
          values in target units
        </Text>
      )}
      {data.info && data.info.length > 0 && (
        <ul className="flex flex-col gap-0.5" data-slot="pipeline-notes">
          {data.info.map(note => (
            <Text as="li" key={note.id} variant="caption" tone="soft">
              {note.message}
            </Text>
          ))}
        </ul>
      )}
    </>
  )
}

function PipelineBody(props: ToolRenderProps) {
  if (!props.result) return <GenericBody {...props} />
  const parsed = PipelineEnvelopeSchema.safeParse(props.result.details)
  if (!parsed.success) {
    return (
      <>
        <InvalidArg what="result" />
        <GenericBody {...props} />
      </>
    )
  }
  const { data, units, hint } = parsed.data
  const outcome = toolOutcome(props.result)
  const args = PipelineArgsSchema.safeParse(props.args)
  const taskId = data.task_id ?? (args.success ? args.data.task_id : undefined)
  const runHref =
    taskId !== undefined && data.experiment_id !== undefined
      ? `/forecasting/${taskId}/result/${data.experiment_id}`
      : null

  return (
    <>
      {outcome === 'blocked' && <Blocked issues={data.issues ?? []} />}
      {(outcome === 'not_found' || outcome === 'refused') && <Refused data={data} />}
      {outcome === 'failed' && <Failed data={data} />}
      {(outcome === 'ok' || outcome === 'not_better_than_baseline') && <Result data={data} units={units} />}
      {runHref && (
        <Link href={runHref} size="sm" data-slot="pipeline-run-link">
          Open run #{data.experiment_id}
        </Link>
      )}
      {hint && (
        <Text variant="caption" tone="soft" leading="relaxed" data-slot="tool-hint">
          {hint}
        </Text>
      )}
    </>
  )
}

export const forecastPipelineRenderer: ToolRenderer = { Summary: PipelineSummary, Body: PipelineBody }
