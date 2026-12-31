import { describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentMarkdown } from '@/components/agent/agent-markdown'
import { answerAsMarkdown } from '@/components/agent/answer-ui/as-markdown'
import { ToolResultsContext } from '@/components/agent/answer-ui/tool-results'
import type { ToolResultMessage } from '@/lib/agent/frames'

const ask = vi.hoisted(() => vi.fn())
vi.mock('@/components/agent/agent-provider', () => ({ useAgentAsk: () => ask, useAgentToken: () => null }))

const fence = (...lines: string[]) => `\`\`\`openui-lang\n${lines.join('\n')}\n\`\`\``

const read = (experimentId: number): ToolResultMessage => ({
  role: 'toolResult',
  id: `r-${experimentId}`,
  toolCallId: `c-${experimentId}`,
  toolName: 'get_experiment',
  content: [],
  isError: false,
  timestamp: 0,
  details: {
    outcome: 'ok',
    data: {
      experiment_id: experimentId,
      name: 'Run',
      dispatch: {
        peak_import_kw: 14.2683,
        peak_import_at: '18:15',
        period_minutes: 60,
        periods: [
          { from: '17:00', grid_import_kw: 9.1, grid_export_kw: 0, demand_kw: 11 },
          { from: '18:00', grid_import_kw: 12.4, grid_export_kw: 0, demand_kw: 12.4 },
        ],
      },
    },
  },
})

describe('interface in an answer', () => {
  it('draws a dispatch from the result the agent read, not from what the agent wrote', async () => {
    render(
      <ToolResultsContext.Provider value={new Map([['c-40', read(40)]])}>
        <AgentMarkdown text={fence('root = View([chart])', 'chart = Dispatch(40)')} />
      </ToolResultsContext.Provider>,
    )
    expect(await screen.findByRole('slider', { name: 'Dispatch of EXP-40, 17:00 to 18:00' })).toBeInTheDocument()
    expect(screen.getByText(/highest import 14\.3 kW at 18:15/i)).toBeInTheDocument()
    expect(screen.queryByText('Solar')).toBeNull()
  })

  it('links to a run whose dispatch the agent has not read', async () => {
    render(<AgentMarkdown text={fence('root = View([chart])', 'chart = Dispatch(41)')} />)
    expect(await screen.findByRole('link', { name: /open exp-41/i })).toHaveAttribute('href', '/optimization/run/41')
  })

  it('sends a follow-up question once the answer is complete', async () => {
    const user = userEvent.setup()
    const text = `${fence('root = View([next])', 'next = FollowUps(["Which building causes the peak?"])')}\n\nEnd`
    const { rerender } = render(<AgentMarkdown streaming text={text} />)
    expect(await screen.findByRole('button', { name: /which building/i })).toBeDisabled()
    rerender(<AgentMarkdown text={text} />)
    await user.click(screen.getByRole('button', { name: /which building/i }))
    expect(ask).toHaveBeenCalledExactlyOnceWith('Which building causes the peak?')
  })

  it('shows each part once it is complete while the answer streams', async () => {
    const source = fence('root = View([figures])', 'figures = Stats([a, b])', 'a = Stat("Import", 97.7775, "kWh")', 'b = Stat("Peak", 14.2683, "kW")')
    const upTo = (end: string) => source.slice(0, source.indexOf(end))
    const { rerender } = render(<AgentMarkdown streaming text={upTo(', "kWh")')} />)
    await vi.dynamicImportSettled()
    expect(screen.queryByText('97.8')).toBeNull()
    rerender(<AgentMarkdown streaming text={upTo('b = ')} />)
    expect(await screen.findByText('97.8')).toBeInTheDocument()
    expect(screen.queryByText('Peak')).toBeNull()
  })

  it('rounds figures without turning a small one into zero', async () => {
    render(
      <AgentMarkdown
        text={fence(
          'root = View([figures, prices])',
          'figures = Stats([a, b, c])',
          'a = Stat("Import", 97.7775, "kWh")',
          'b = Stat("Price", 0.0042, "EUR/kWh")',
          'c = Stat("Export", 0, "kWh")',
          'prices = Bars("Price", "EUR/kWh", [{name: "Night", value: 0.14}, {name: "Day", value: 0.004}])',
        )}
      />,
    )
    for (const figure of ['97.8', '0.0042', '0', '0.14 EUR/kWh', '0.0040 EUR/kWh']) {
      expect(await screen.findByText(figure)).toBeInTheDocument()
    }
  })

  it('says when a part is missing and shows what the agent wrote', async () => {
    const user = userEvent.setup()
    const text = fence('root = View([figures])', 'figures = Stats([a, b])', 'a = Stat("Import", "97.8", "kWh")', 'b = Stat("Peak", 14.2683, "kW")')
    const { container, rerender } = render(<AgentMarkdown streaming text={text} />)
    expect(await screen.findByText('Peak')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /could not be drawn/i })).toBeNull()
    rerender(<AgentMarkdown text={text} />)
    await user.click(await screen.findByRole('button', { name: /could not be drawn/i }))
    await waitFor(() => expect(container).toHaveTextContent('Stat("Import", "97.8", "kWh")'))
  })

  it('does not report a loss when everything was drawn', async () => {
    const text = fence('root = View([risk])', 'risk = Callout("warning", "The peak is not limited")')
    const { rerender } = render(<AgentMarkdown streaming text={text.slice(0, 40)} />)
    rerender(<AgentMarkdown text={text} />)
    expect(await screen.findByRole('note')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /could not be drawn/i })).toBeNull()
  })

  it('leaves a gap for a missing value and reads points with the arrow keys', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <AgentMarkdown text={fence('root = View([l])', 'l = Lines("Price", "€", ["00:00", "01:00", "02:00", "03:00"], [{name: "Day ahead", values: [60, 64, null, 70]}])')} />,
    )
    const chart = await screen.findByRole('slider', { name: 'Price, 00:00 to 03:00' })
    // Two stretches, and an axis that does not reach down to a made-up 0.
    expect(container.querySelector('path[stroke]')?.getAttribute('d')?.match(/M/g)).toHaveLength(2)
    expect(screen.queryByText('0')).toBeNull()
    chart.focus()
    await user.keyboard('{ArrowRight}')
    expect(chart).toHaveAttribute('aria-valuetext', '01:00: Day ahead 64.0 €')
    await user.keyboard('{ArrowRight}')
    expect(chart).toHaveAttribute('aria-valuetext', '02:00: Day ahead — €')
    await user.keyboard('{End}{ArrowRight}')
    expect(chart).toHaveAttribute('aria-valuetext', '03:00: Day ahead 70.0 €')
  })

  it('copies interface as lists and tables', () => {
    const text = [
      'The peak did not move.',
      '',
      fence(
        'root = View([figures, chart, shares, risk])',
        'figures = Stats([a, b])',
        'a = Stat("Import", 97.7775, "kWh")',
        'b = Stat("Peak", 14.2683, "kW", "at 18:15")',
        'chart = Dispatch(40)',
        'shares = Bars("Demand", "kWh", [{name: "A|B", value: 41.2}])',
        'risk = Callout("warning", "No limit", "Set one.")',
      ),
      '',
      'That is all.',
      '',
      fence('root = View([next])', 'next = FollowUps(["Why?"])'),
    ].join('\n')
    expect(answerAsMarkdown(text, new Map([['c-40', read(40)]]))).toMatchInlineSnapshot(`
      "The peak did not move.

      - Import: 97.8 kWh
      - Peak: 14.3 kW (at 18:15)

      **Dispatch of EXP-40** (kW, averages over 60 minutes; highest import 14.3 kW at 18:15)

      | From | Grid import | Grid export | Demand |
      | --- | --- | --- | --- |
      | 17:00 | 9.1 | 0 | 11 |
      | 18:00 | 12.4 | 0 | 12.4 |

      **Demand**

      |  | kWh |
      | --- | --- |
      | A\\|B | 41.2 |

      > **No limit**
      > Set one.

      That is all."
    `)
    const broken = fence('Sorry')
    expect(answerAsMarkdown(broken, new Map())).toBe(broken)
  })

  it('shows the source when nothing in it can be drawn', async () => {
    const { container } = render(<AgentMarkdown text={fence('Sorry, I could not do that')} />)
    await waitFor(() => expect(container).toHaveTextContent('Sorry, I could not do that'))
  })
})
