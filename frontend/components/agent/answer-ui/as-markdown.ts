import { createParser, type ElementNode } from '@openuidev/react-lang'
import type { ToolResultMessage } from '@/lib/agent/frames'
import { ANSWER_UI_FENCE } from '@/lib/agent/heal-markdown'
import { answerLibrary, formatFigure } from './library'
import { findExperimentDispatch } from './tool-results'

type Results = ReadonlyMap<string, ToolResultMessage>

const parser = createParser(answerLibrary.toJSONSchema(), 'View')
const FENCE = new RegExp(`^\`\`\`${ANSWER_UI_FENCE}[ \\t]*\\n([\\s\\S]*?)^\`\`\`[ \\t]*$`, 'gm')

const cell = (value: unknown) => {
  if (value === null || value === undefined) return ''
  // 4.600000000000005 is 4.6 with the noise of a sum.
  return typeof value === 'number' ? String(Number(value.toPrecision(10))) : String(value).replaceAll('|', '\\|')
}
const row = (cells: readonly unknown[]) => `| ${cells.map(cell).join(' | ')} |`
const table = (head: readonly string[], rows: readonly (readonly unknown[])[]) =>
  [row(head), row(head.map(() => '---')), ...rows.map(row)].join('\n')

/** One part of the interface as Markdown. The parser has checked the props against the library. */
function partAsMarkdown({ typeName, props }: ElementNode, results: Results): string {
  switch (typeName) {
    case 'Stats':
      return (props.items as ElementNode[])
        .map(({ props: stat }) => {
          const figure = [formatFigure(stat.value as number), stat.unit].filter(Boolean).join(' ')
          return `- ${stat.label}: ${figure}${stat.note ? ` (${stat.note})` : ''}`
        })
        .join('\n')
    case 'Bars': {
      const items = props.items as { name: string; value: number }[]
      return `**${props.title}**\n\n${table(['', props.unit as string], items.map(item => [item.name, item.value]))}`
    }
    case 'Lines': {
      const series = props.series as { name: string; values: (number | null)[] }[]
      const rows = (props.x as string[]).map((x, i) => [x, ...series.map(line => line.values[i])])
      return `**${props.title}** (${props.unit})\n\n${table(['', ...series.map(line => line.name)], rows)}`
    }
    case 'Dispatch': {
      const id = props.experiment_id as number
      const run = findExperimentDispatch(results, id)
      if (!run) return `Dispatch of EXP-${id}`
      const { periods, period_minutes, peak_import_kw, peak_import_at } = run.dispatch
      const columns = [
        ['Grid import', 'grid_import_kw'],
        ['Grid export', 'grid_export_kw'],
        ['Demand', 'demand_kw'],
        ['Solar', 'pv_kw'],
        ['Battery charge', 'battery_charge_kw'],
        ['Battery discharge', 'battery_discharge_kw'],
      ] as const
      const shown = columns.filter(([, key]) => periods.some(period => period[key] !== undefined))
      return [
        `**Dispatch of EXP-${id}** (kW, averages over ${period_minutes} minutes; highest import ${formatFigure(peak_import_kw)} kW at ${peak_import_at})`,
        table(
          ['From', ...shown.map(([name]) => name)],
          periods.map(period => [period.from, ...shown.map(([, key]) => period[key])]),
        ),
      ].join('\n\n')
    }
    case 'Callout':
      return `> **${props.title}**${props.text ? `\n> ${String(props.text).replaceAll('\n', '\n> ')}` : ''}`
    default:
      // Follow-up questions are buttons, not part of the answer.
      return ''
  }
}

/** The answer as a person would paste it elsewhere: figures and charts as lists and tables. */
export function answerAsMarkdown(text: string, results: Results): string {
  return text
    .replace(FENCE, (fence, source: string) => {
      const { root } = parser.parse(source)
      if (!root) return fence
      return (root.props.parts as ElementNode[]).map(part => partAsMarkdown(part, results)).filter(Boolean).join('\n\n')
    })
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
