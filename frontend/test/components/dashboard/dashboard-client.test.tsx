import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AGENT_PROMPT_SUGGESTIONS } from '@/components/agent/agent-composer'
import { DashboardClient } from '@/components/dashboard/dashboard-client'
import { getEnvironments, getExperimentResults, getExperiments, type Environment, type Experiment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import type * as ChartModule from '@/components/charts/energy-time-series-chart'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { name: 'Alex Doe', accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/components/agent/agent-provider', () => ({ useAgent: () => agent }))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironments: vi.fn(),
  getExperiments: vi.fn(),
  getExperimentResults: vi.fn(),
}))

const environment = (id: number, name: string, environment_type: Environment['environment_type']): Environment => ({
  id,
  name,
  description: null,
  environment_type,
  status: 'PUBLISHED',
  country: 'NL',
  latitude: null,
  longitude: null,
  metadata: null,
  created_at: '2026-04-22T10:00:00.000Z',
  updated_at: '2026-04-22T10:00:00.000Z',
})

const environments = [environment(7, 'Amsterdam District', 'BUILDING'), environment(9, 'Rotterdam LEC', 'LEC')]

const run: Experiment = {
  id: 40,
  name: 'LEC dispatch',
  environmentId: 9,
  environmentName: 'Rotterdam LEC',
  engineId: 'metalearn',
  engineName: 'metalearn',
  service: 'optimisation',
  datasetId: 2,
  targetColumn: null,
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['metalearn_gurobi_aggregator'],
  kpiIds: [],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-05-12T15:10:00Z',
  completedAt: '2026-05-12T15:11:00Z',
  durationSec: 4,
  forecastHorizonDays: 1,
}

// The agent pane's state is the provider's; the bar only reads and calls it.
const agent = vi.hoisted(() => ({
  draft: '',
  setDraft: vi.fn(),
  open: vi.fn(),
  isOpen: false,
  send: vi.fn(),
  pending: false,
  enqueue: vi.fn(),
  newConversation: vi.fn(),
}))

// echarts needs a canvas; the chart is only asked what it was given.
vi.mock('@/components/charts/energy-time-series-chart', async (importOriginal) => ({
  ...(await importOriginal<typeof ChartModule>()),
  EnergyTimeSeriesChart: ({ labels, series }: { labels: string[]; series: { values: number[] }[] }) => (
    <div data-testid="dispatch-chart">
      {labels.length} samples, pv {series[0].values[0]} to {series[0].values[labels.length - 1]}
    </div>
  ),
}))

describe('DashboardClient', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    agent.draft = ''
    agent.pending = false
    agent.send.mockResolvedValue(true)
  })

  beforeEach(() => {
    vi.mocked(getEnvironments).mockResolvedValue(environments)
    vi.mocked(getExperiments).mockResolvedValue([run, { ...run, id: 41, service: 'forecasting', environmentId: 7 }])
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: { aggregator_margin_eur: 13.69, self_sufficiency_pct: 1.4 },
      buildingNames: ['North Office', 'South Housing'],
      buildingChartData: {},
    })
  })

  it('puts the environment with the newest run first and shows that run, its configuration and figures', async () => {
    render(<DashboardClient />)

    const tabs = await screen.findAllByRole('tab')
    // Forecast runs do not count: only Rotterdam has an optimisation run, so it leads and is selected.
    expect(tabs[0]).toHaveAccessibleName(/^Rotterdam LEC, Energy community, 1 run/)
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { level: 2, name: 'LEC dispatch' })).toBeInTheDocument()
    expect(screen.getByText('Gurobi aggregator').closest('[title]')).toHaveAttribute('title', 'metalearn_gurobi_aggregator')
    expect(await screen.findByRole('link', { name: 'Open result' })).toHaveAttribute('href', '/optimization/run/40')
    expect(await screen.findByText('Aggregator margin')).toBeInTheDocument()
    expect(screen.queryByText('Cost saving')).not.toBeInTheDocument()
    expect(getExperimentResults).toHaveBeenCalledTimes(1)
  })

  it('shows what an environment is when it has no run, without reading any result', async () => {
    render(<DashboardClient />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: /^Amsterdam District/ }))
    expect(await screen.findByText('No optimisation result yet')).toBeInTheDocument()
    expect(screen.getByText('Published')).toBeInTheDocument()
    expect(getExperimentResults).toHaveBeenCalledTimes(1)
  })

  it('points to the environments page when there are none', async () => {
    vi.mocked(getEnvironments).mockResolvedValue([])
    render(<DashboardClient />)

    expect(await screen.findByText('No environments yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /new environment/i })).toHaveAttribute('href', '/environments')
  })

  it('says Home did not load and retries', async () => {
    vi.mocked(getEnvironments).mockRejectedValueOnce(new Error('API error 502'))
    render(<DashboardClient />)

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(screen.getByRole('heading', { level: 2, name: 'LEC dispatch' })).toBeInTheDocument())
  })

  describe('AI prompt', () => {
    const field = () => screen.findByRole('textbox', { name: 'Ask the AI agent' })

    it('says which run it is next to, and typing or focusing does not open the agent pane', async () => {
      render(<DashboardClient />)
      const input = await field()

      expect(input).toHaveAttribute('placeholder', 'Ask the agent about EXP-40')
      expect(await screen.findByText('Rotterdam LEC · EXP-40 · North Office')).toBeInTheDocument()
      fireEvent.focus(input)
      fireEvent.change(input, { target: { value: 'hi' } })
      expect(agent.setDraft).toHaveBeenCalledWith('hi')
      expect(agent.open).not.toHaveBeenCalled()
      expect(agent.send).not.toHaveBeenCalled()
    })

    it('offers examples that name the run, puts the chosen one in the field and keeps focus there', async () => {
      const user = userEvent.setup()
      render(<DashboardClient />)
      const input = await field()

      await user.click(screen.getByRole('button', { name: 'Example prompts' }))
      await user.click(await screen.findByRole('menuitem', { name: 'What drove the result of EXP-40?' }))

      expect(agent.setDraft).toHaveBeenLastCalledWith('What drove the result of EXP-40?')
      expect(agent.send).not.toHaveBeenCalled()
      await waitFor(() => expect(input).toHaveFocus())
    })

    it('creates a new conversation, sends the text into the agent pane on submit, and clears the field', async () => {
      agent.draft = 'Explain EXP-40'
      render(<DashboardClient />)
      await field()

      expect(screen.queryByRole('button', { name: 'New chat' })).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Send to the AI agent' }))
      await waitFor(() => expect(agent.send).toHaveBeenCalledWith('Explain EXP-40'))
      expect(agent.newConversation).toHaveBeenCalledTimes(1)
      expect(agent.newConversation.mock.invocationCallOrder[0]).toBeLessThan(agent.send.mock.invocationCallOrder[0])
      expect(agent.open).toHaveBeenCalled()
      expect(agent.setDraft).toHaveBeenCalledWith('')
    })

    it('sends on Enter but not on Shift+Enter', async () => {
      agent.draft = 'Explain EXP-40'
      render(<DashboardClient />)
      const input = await field()

      fireEvent.keyDown(input, { key: 'Enter', shiftKey: true, keyCode: 13 })
      expect(agent.send).not.toHaveBeenCalled()
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
      await waitFor(() => expect(agent.send).toHaveBeenCalledTimes(1))
    })

    it('lets Enter confirm an IME composition instead of sending', async () => {
      agent.draft = 'Việt'
      render(<DashboardClient />)
      const input = await field()

      fireEvent.compositionStart(input)
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 229, isComposing: true })
      fireEvent.compositionEnd(input)
      // WebKit's confirming Enter arrives after compositionend.
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
      expect(agent.send).not.toHaveBeenCalled()

      const tick = Promise.withResolvers<void>()
      setTimeout(tick.resolve, 1)
      await act(() => tick.promise)
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
      await waitFor(() => expect(agent.send).toHaveBeenCalledWith('Việt'))
    })

    it.each(['', '   \n '])('does not send a blank prompt (%j)', async (blank) => {
      agent.draft = blank
      render(<DashboardClient />)
      const input = await field()

      expect(screen.getByRole('button', { name: 'Send to the AI agent' })).toBeDisabled()
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
      fireEvent.submit(input.closest('form')!)
      await act(() => Promise.resolve())
      expect(agent.send).not.toHaveBeenCalled()
      expect(agent.enqueue).not.toHaveBeenCalled()
      expect(agent.open).not.toHaveBeenCalled()
    })

    it.each([
      ['is refused', () => agent.send.mockResolvedValue(false)],
      ['throws', () => agent.send.mockRejectedValue(new Error('offline'))],
    ])('gives the text back and says so when the send %s', async (_, fail) => {
      fail()
      agent.draft = 'Explain EXP-40'
      render(<DashboardClient />)
      await field()

      fireEvent.click(screen.getByRole('button', { name: 'Send to the AI agent' }))
      expect(await screen.findByRole('alert')).toHaveTextContent('Not sent. Your message is still here.')
      expect(agent.setDraft).toHaveBeenLastCalledWith('Explain EXP-40')

      // Editing the text clears the message.
      fireEvent.change(await field(), { target: { value: 'Explain EXP-40 again' } })
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    it('queues the message while the agent is working instead of starting a new conversation', async () => {
      agent.pending = true
      agent.draft = 'And EXP-41?'
      render(<DashboardClient />)
      await field()

      fireEvent.click(screen.getByRole('button', { name: 'Queue for the AI agent' }))
      await waitFor(() => expect(agent.enqueue).toHaveBeenCalledWith('And EXP-41?'))
      expect(agent.send).not.toHaveBeenCalled()
      expect(agent.newConversation).not.toHaveBeenCalled()
    })

    it('keeps the prompt, with the examples of the agent pane, when Home did not load', async () => {
      vi.mocked(getEnvironments).mockRejectedValue(new Error('API error 502'))
      const user = userEvent.setup()
      render(<DashboardClient />)
      const input = await field()

      expect(input).toHaveAttribute('placeholder', 'Ask the agent')
      expect(screen.getByText('No run in view')).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Example prompts' }))
      expect(await screen.findByRole('menuitem', { name: AGENT_PROMPT_SUGGESTIONS[0] })).toBeInTheDocument()
    })

    it('blurs the workspace on focus and lets the scope dropdown switch to create-environment prompting', async () => {
      const user = userEvent.setup()
      render(<DashboardClient />)
      const input = await field()

      await user.click(input)
      expect(screen.getByTestId('composer-blur-backdrop')).toHaveClass('opacity-100')
      expect(screen.getByRole('region', { name: 'AI prompt options' })).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: 'Prompt scope and mode' }))
      await user.click(await screen.findByRole('menuitem', { name: /Create new environment/i }))
      await user.click(screen.getByRole('button', { name: /Residential energy community/i }))

      expect(agent.setDraft).toHaveBeenLastCalledWith(
        'Create a new LEC environment in Eindhoven with 4 residential buildings, rooftop PV, EV chargers, and a shared 100 kWh battery',
      )
      expect(agent.open).not.toHaveBeenCalled()
      expect(agent.send).not.toHaveBeenCalled()
    })

    it('exposes model/thinking settings, usage check, attach, and mic controls inside the composer', async () => {
      const user = userEvent.setup()
      render(<DashboardClient />)
      await field()

      await user.click(screen.getByRole('button', { name: 'Model and thinking settings' }))
      expect(await screen.findByText('Thinking mode')).toBeInTheDocument()
      await user.click(screen.getByRole('radio', { name: 'Deep' }))

      await user.click(screen.getByRole('button', { name: 'Usage check' }))
      expect(await screen.findByText('Usage check')).toBeInTheDocument()
      expect(screen.getByLabelText('Attach file')).toBeInTheDocument()
      expect(screen.getByLabelText('Voice input')).toBeInTheDocument()
    })
  })

  it('opens the dispatch calendar popover inside the chart to pick a day', async () => {
    const user = userEvent.setup()
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: {},
      chartData: [
        { t: '2026-05-12T00:00:00', pv: 1, gridImport: 8.4 },
        { t: '2026-05-13T00:00:00', pv: 9, gridImport: 4.2 },
      ],
    })
    render(<DashboardClient />)

    expect(await screen.findByTestId('dispatch-chart')).toHaveTextContent('1 samples, pv 1 to 1')
    await user.click(screen.getByRole('combobox', { name: 'Choose day' }))
    expect(await screen.findByText('Dispatch calendar')).toBeInTheDocument()
    // Short runs default to Week view with live day telemetry, and can switch to bounded Month view.
    expect(screen.getByRole('grid', { name: 'Dispatch week' })).toBeInTheDocument()
    expect(screen.getByText(/8\.4 kW/)).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Month' }))
    expect(screen.getByRole('grid', { name: 'Dispatch month' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous month' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next month' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Last day' }))
    expect(screen.getByTestId('dispatch-chart')).toHaveTextContent('1 samples, pv 9 to 9')
  })

  it('steps through the days of the dispatch by its own time steps and stops at the first and last day', async () => {
    // 48 hourly steps: the clock wraps at 24, the time step does not.
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: {},
      chartData: Array.from({ length: 48 }, (_, step) => ({ t: `${String(step % 24).padStart(2, '0')}:00`, timeStep: step, pv: step })),
    })
    render(<DashboardClient />)

    expect(await screen.findByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 0 to 23')
    expect(screen.getByRole('button', { name: 'Previous day' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next day' }))
    expect(screen.getByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 24 to 47')
    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: 'Choose day' })).toHaveTextContent('Day 2')
  })

  it('keeps the day picker visible and disables both bounds for a single-day result', async () => {
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: {},
      chartData: Array.from({ length: 24 }, (_, step) => ({ t: `${String(step).padStart(2, '0')}:00`, timeStep: step, pv: step })),
    })
    render(<DashboardClient />)

    expect(await screen.findByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 0 to 23')
    expect(screen.getByRole('combobox', { name: 'Choose day' })).toHaveTextContent('Day 1')
    expect(screen.getByRole('button', { name: 'Previous day' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
  })

  it('distinguishes a failed result fetch from an empty run and retries cleanly', async () => {
    vi.mocked(getExperimentResults)
      .mockRejectedValueOnce(new Error('503 Result Store Unavailable'))
      .mockResolvedValueOnce({
        metrics: { aggregator_margin_eur: 19.5 },
        buildingNames: ['North Office'],
        buildingChartData: {},
      })
    render(<DashboardClient />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/503 Result Store Unavailable/i)

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(await screen.findByText('Aggregator margin')).toBeInTheDocument()
    expect(getExperimentResults).toHaveBeenCalledTimes(2)
  })
})
