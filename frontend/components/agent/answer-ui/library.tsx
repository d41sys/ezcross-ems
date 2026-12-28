'use client'

import './no-devtools'
import { createLibrary, defineComponent, useIsStreaming, useTriggerAction, type PromptOptions } from '@openuidev/react-lang'
import { z } from 'zod'
import { Alert, BarList, Link, Text } from '@/components/ui'
import { ANSWER_UI_FENCE } from '@/lib/agent/heal-markdown'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { LineChart, type LineSeries } from '../line-chart'
import { PromptList } from '../prompt-list'
import { useExperimentDispatch } from './tool-results'

/*
 * The components the agent can put in an answer, written in OpenUI Lang (thesysdev/openui) and drawn
 * with the parts of this app. The order of the props is the order of the arguments in the language.
 *
 * A change here changes what the agent is told: run `pnpm exec vitest run --project unit
 * answer-ui-prompt -u` to write the new prompt into the harness.
 */

const PANEL = 'rounded-lg border border-(--border-subtle) bg-linear-to-b from-(--surface-subtle) to-(--surface-bg) to-60% p-3.5'
const SERIES_COLORS = ['var(--series-cat-1)', 'var(--series-cat-2)', 'var(--series-cat-5)', 'var(--series-cat-7)', 'var(--series-cat-3)']

/** 97.7775 reads as 97.8 and 1234.56 as 1,235; below 1 two figures stay, so 0.0042 does not read as 0. */
export function formatFigure(value: number): string {
  const size = Math.abs(value)
  if (Number.isInteger(value) || size >= 1000) return formatNumber(value, 0)
  return formatNumber(value, size >= 1 ? 1 : Math.min(6, 1 - Math.floor(Math.log10(size))))
}

function PanelTitle({ children }: { children: string }) {
  return (
    <Text as="h4" variant="body" weight="medium">
      {children}
    </Text>
  )
}

const Stat = defineComponent({
  name: 'Stat',
  description:
    'One key figure. The label has at most 4 words, the value is the exact number from the tool (the interface rounds it), the note a few words of context.',
  props: z.object({
    label: z.string(),
    value: z.number(),
    unit: z.string().optional(),
    note: z.string().optional(),
  }),
  component: ({ props }) => (
    <div data-slot="answer-stat" className="flex min-w-0 flex-col gap-1">
      <span className="flex items-baseline gap-1">
        <Text as="span" weight="semibold" className="text-[22px] leading-none tabular-nums">
          {formatFigure(props.value)}
        </Text>
        {props.unit && (
          <Text as="span" size="sm" tone="soft">
            {props.unit}
          </Text>
        )}
      </span>
      <Text as="span" size="xs" tone="soft">
        {props.label}
      </Text>
      {props.note && (
        <Text as="span" size="xs" tone="muted">
          {props.note}
        </Text>
      )}
    </div>
  ),
})

const Stats = defineComponent({
  name: 'Stats',
  description: 'Two to four key figures side by side.',
  props: z.object({ items: z.array(Stat.ref) }),
  component: ({ props, renderNode }) =>
    // The figures come after the list that names them.
    props.items.length === 0 ? null : (
      <div data-slot="answer-stats" className={cn(PANEL, 'grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-3.5')}>
        {renderNode(props.items)}
      </div>
    ),
})

const Bars = defineComponent({
  name: 'Bars',
  description: 'Horizontal bars that compare one quantity between items. Values are 0 or more.',
  props: z.object({
    title: z.string(),
    unit: z.string(),
    items: z.array(z.object({ name: z.string(), value: z.number(), highlight: z.boolean().optional() })),
  }),
  component: ({ props }) => (
    <section data-slot="answer-bars" aria-label={props.title} className={cn(PANEL, 'flex flex-col gap-2.5')}>
      <PanelTitle>{props.title}</PanelTitle>
      <BarList
        variant="rounded"
        data={props.items.map(item => ({ name: item.name, value: item.value, highlighted: item.highlight }))}
        valueFormatter={value => `${formatFigure(value)} ${props.unit}`}
      />
    </section>
  ),
})

const Lines = defineComponent({
  name: 'Lines',
  description:
    'Line chart for a short series you read from a tool: at most 5 lines of at most 48 points, each as long as x. For the dispatch of an experiment use Dispatch.',
  props: z.object({
    title: z.string(),
    unit: z.string(),
    x: z.array(z.string()),
    series: z.array(z.object({ name: z.string(), values: z.array(z.number()) })),
  }),
  component: ({ props }) => {
    const series: LineSeries[] = props.series.slice(0, SERIES_COLORS.length).map((line, i) => ({
      name: line.name,
      values: line.values.slice(0, props.x.length),
      color: SERIES_COLORS[i]!,
      area: props.series.length === 1,
    }))
    if (props.x.length < 2 || series.length === 0) return null
    return (
      <section data-slot="answer-lines" aria-label={props.title} className={cn(PANEL, 'flex flex-col gap-2.5')}>
        <PanelTitle>{props.title}</PanelTitle>
        <LineChart x={props.x} series={series} unit={props.unit} label={props.title} />
      </section>
    )
  },
})

function DispatchPanel({ experimentId }: { experimentId: number }) {
  const run = useExperimentDispatch(experimentId)
  if (!run) {
    return (
      <Text as="p" size="sm" tone="soft">
        The dispatch of this run is not in this conversation. <Link href={`/optimization/run/${experimentId}`}>Open EXP-{experimentId}</Link>
      </Text>
    )
  }
  const { periods, peak_import_kw, peak_import_at, period_minutes } = run.dispatch
  const line = (name: string, color: string, value: (period: (typeof periods)[number]) => number | undefined, area?: boolean): LineSeries => ({
    name,
    color,
    area,
    values: periods.map(value),
  })
  const has = (key: keyof (typeof periods)[number]) => periods.some(period => period[key] !== undefined)
  const series = [
    line('Grid', 'var(--series-grid)', period => period.grid_import_kw - period.grid_export_kw, true),
    ...(has('demand_kw') ? [line('Demand', 'var(--series-load)', period => period.demand_kw)] : []),
    ...(has('pv_kw') ? [line('Solar', 'var(--series-pv)', period => period.pv_kw)] : []),
    ...(has('battery_charge_kw') || has('battery_discharge_kw')
      ? [line('Battery', 'var(--series-battery)', period => (period.battery_discharge_kw ?? 0) - (period.battery_charge_kw ?? 0))]
      : []),
  ]
  return (
    <section data-slot="answer-dispatch" aria-label={`Dispatch of EXP-${experimentId}`} className={cn(PANEL, 'flex flex-col gap-2.5')}>
      <header className="flex items-center justify-between gap-3">
        <PanelTitle>{`Dispatch of EXP-${experimentId}`}</PanelTitle>
        <Link href={`/optimization/run/${experimentId}`} size="sm" className="shrink-0">
          Open run
        </Link>
      </header>
      <LineChart x={periods.map(period => period.from)} series={series} unit="kW" label={`Dispatch of EXP-${experimentId}`} />
      <Text as="p" size="xs" tone="muted" className="tabular-nums">
        Averages over {formatNumber(period_minutes)} minutes. Highest import {formatNumber(peak_import_kw, 1)} kW at {peak_import_at}. The battery is above 0
        when it delivers.
      </Text>
    </section>
  )
}

const Dispatch = defineComponent({
  name: 'Dispatch',
  description:
    'Chart of grid, demand, solar and battery power of an optimisation experiment. It takes the numbers from your get_experiment result, so never retype them.',
  props: z.object({ experiment_id: z.number() }),
  component: ({ props }) => <DispatchPanel experimentId={props.experiment_id} />,
})

const Callout = defineComponent({
  name: 'Callout',
  description: 'One finding or risk the reader must not miss.',
  props: z.object({ tone: z.enum(['info', 'success', 'warning', 'danger']), title: z.string(), text: z.string().optional() }),
  component: ({ props }) => <Alert role="note" variant={props.tone} title={props.title} description={props.text} />,
})

const FollowUps = defineComponent({
  name: 'FollowUps',
  description: 'Two or three short questions the user can send with one click, in their words, that your tools can answer. Always last.',
  props: z.object({ questions: z.array(z.string()) }),
  component: function FollowUpList({ props }) {
    const ask = useTriggerAction()
    const streaming = useIsStreaming()
    return (
      // The rows' own 8px puts their words under the words of the answer.
      <div className="-mx-2">
        <PromptList prompts={props.questions} label="Follow-up questions" disabled={streaming} onPick={question => void ask(question)} />
      </div>
    )
  },
})

const View = defineComponent({
  name: 'View',
  description: 'Stacks the parts of the interface.',
  props: z.object({
    parts: z.array(z.union([Stats.ref, Dispatch.ref, Lines.ref, Bars.ref, Callout.ref, FollowUps.ref])),
  }),
  component: ({ props, renderNode }) => <div className="flex flex-col gap-3">{renderNode(props.parts)}</div>,
})

export const answerLibrary = createLibrary({
  root: 'View',
  components: [View, Stats, Stat, Dispatch, Lines, Bars, Callout, FollowUps],
})

const example = (body: string) => `\`\`\`${ANSWER_UI_FENCE}\n${body}\n\`\`\``

/**
 * What the agent is told about the library. OpenUI's own `inlineMode` is off: it asks for text only when
 * the user asks a question, and here every message is one.
 */
export const answerPromptOptions: PromptOptions = {
  preamble: `# How answers are drawn

The chat draws your answer as Markdown. A fenced block with the language \`${ANSWER_UI_FENCE}\` is drawn as interface, written in OpenUI Lang as described here. Text outside the fences stays Markdown. Each block is a program of its own with its own \`root\`. Never mention the language or the fences to the user.`,
  additionalRules: [
    'Start with one or two sentences that answer the question. Then at most one interface block with the evidence, then the rest of the explanation.',
    'Use interface when the answer has key figures, a dispatch, a comparison or a series. A short or purely textual answer has none.',
    'There is no component for tables or forms: write a table in Markdown.',
    'Do not say the same thing in interface and in text or a table. Leave out of the text what a chart already shows.',
    'Every figure in interface comes from a tool result, with its unit.',
    'Keep the answer short. After the interface write at most 120 words, with one table at most. What you leave out belongs in FollowUps. Write more only when the user asks for detail.',
    'Use one Stats with the figures that answer the question, not every figure you have. No emoji, no numbered headings and no conclusion that repeats the start.',
    'After you explain an experiment that has a dispatch, show it with Dispatch(experiment_id).',
    'Put FollowUps in a second block at the very end, only when a next question is likely.',
    'Write labels and questions in the language of the user.',
  ],
  examples: [
    [
      'The peak did not move: the batteries are empty before the evening starts.',
      '',
      example(
        [
          'root = View([figures, chart])',
          'figures = Stats([bought, peak])',
          'bought = Stat("Grid import", 97.7775, "kWh")',
          'peak = Stat("Highest import", 14.2683, "kW", "at 18:15")',
          'chart = Dispatch(40)',
        ].join('\n'),
      ),
      '',
      'The batteries charge at night, when power is cheapest, and deliver between 17:00 and 19:00.',
      '',
      example('root = View([next])\nnext = FollowUps(["Which building causes the peak?", "Compare EXP-40 with my other runs"])'),
    ].join('\n'),
  ],
}
