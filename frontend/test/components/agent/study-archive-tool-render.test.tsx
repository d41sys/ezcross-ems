import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ToolView } from '@/components/agent/tool-render/tool-view'
import { executeAgentReadTool, listAgentTools } from '@/lib/api/agent'

const ok = (details: unknown) => ({ content: [], isError: false, details })

describe('study-archive agent tool renderers', () => {
  it('renders list_environments summary and site table with counts', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="list_environments"
        args={{ country: 'NL', limit: 20 }}
        result={ok({
          outcome: 'ok',
          data: {
            total: 2,
            environments: [
              {
                id: 7,
                name: 'Eindhoven Microgrid',
                country: 'NL',
                environment_type: 'LEC',
                status: 'PUBLISHED',
                building_count: 5,
                asset_count: 8,
                simulation_count: 3,
                latest_simulation_status: 'COMPLETED',
              },
            ],
          },
        })}
      />,
    )

    expect(screen.getByText('2 environments · NL')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: list_environments/i }))

    expect(screen.getByText('Eindhoven Microgrid')).toBeInTheDocument()
    expect(screen.getByText('NL')).toBeInTheDocument()
    expect(screen.getByText('Published')).toBeInTheDocument()
    expect(screen.getByText('Showing 1 of 2 environments.')).toBeInTheDocument()
  })

  it('renders get_environment_summary totals strip, asset table, and LECs', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="get_environment_summary"
        args={{ environment_id: 7 }}
        result={ok({
          outcome: 'ok',
          data: {
            found: true,
            environment: {
              id: 7,
              name: 'Eindhoven Microgrid',
              description: 'Campus energy hub',
              country: 'NL',
              environment_type: 'LEC',
              status: 'PUBLISHED',
              latitude: 51.44,
              longitude: 5.47,
            },
            buildings: [
              {
                id: 1,
                name: 'Block A',
                building_type: 'OFFICE',
                floor_area_m2: 1200,
                is_energy_hub: true,
                lec_id: 2,
              },
            ],
            assets: [
              {
                id: 10,
                name: 'Rooftop Solar',
                asset_type: 'SOLAR_PV',
                capacity_kw: 150,
                storage_kwh: null,
                efficiency: 0.96,
                building_id: 1,
              },
              {
                id: 11,
                name: 'Campus BESS',
                asset_type: 'BATTERY',
                capacity_kw: 75,
                storage_kwh: 250,
                efficiency: 0.92,
                building_id: 1,
              },
            ],
            lecs: [{ id: 2, name: 'North LEC', transformer_capacity_kw: 400 }],
            totals: {
              building_count: 1,
              total_floor_area_m2: 1200,
              asset_count: 2,
              total_pv_kw: 150,
              total_bess_kwh: 250,
              total_bess_kw: 75,
            },
          },
        })}
      />,
    )

    expect(screen.getByText('Eindhoven Microgrid · NL')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: get_environment_summary/i }))

    expect(screen.getByText('150 kW')).toBeInTheDocument()
    expect(screen.getByText('250 kWh')).toBeInTheDocument()
    expect(screen.getByText('Rooftop Solar')).toBeInTheDocument()
    expect(screen.getByText('Campus BESS')).toBeInTheDocument()
    expect(screen.getByText('North LEC (400 kW)')).toBeInTheDocument()
  })

  it('renders not-found message for inaccessible environment summary', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="get_environment_summary"
        args={{ environment_id: 999 }}
        result={ok({
          outcome: 'ok',
          data: {
            found: false,
            environment: null,
            buildings: [],
            assets: [],
            lecs: [],
            totals: {
              building_count: 0,
              total_floor_area_m2: 0,
              asset_count: 0,
              total_pv_kw: 0,
              total_bess_kwh: 0,
              total_bess_kw: 0,
            },
          },
        })}
      />,
    )

    expect(screen.getByText('Environment #999 · not found')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: get_environment_summary/i }))
    expect(screen.getByText('Environment not found or not accessible.')).toBeInTheDocument()
  })

  it('renders list_simulation_runs with algorithm, status, horizon, and cost', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="list_simulation_runs"
        args={{ status: 'COMPLETED', algorithm: 'MILP' }}
        result={ok({
          outcome: 'ok',
          data: {
            total: 1,
            simulations: [
              {
                id: 42,
                environment_id: 7,
                environment_name: 'Eindhoven Microgrid',
                scenario_name: 'Balanced',
                strategy_name: 'MILP Dispatch',
                algorithm: 'MILP',
                status: 'COMPLETED',
                horizon_hours: 24,
                solve_time_s: 0.42,
                created_at: '2026-01-01T00:00:00Z',
                completed_at: '2026-01-01T00:00:01Z',
                kpis: { total_cost_eur: 240.5 },
              },
            ],
          },
        })}
      />,
    )

    expect(screen.getByText('1 simulation run · MILP · COMPLETED')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: list_simulation_runs/i }))

    expect(screen.getByText('#42')).toBeInTheDocument()
    expect(screen.getByText('MILP Dispatch')).toBeInTheDocument()
    expect(screen.getByText('24 h')).toBeInTheDocument()
    expect(screen.getByText('€240.5')).toBeInTheDocument()
  })

  it('renders compare_runs_baseline_delta with baseline vs candidate deltas and DigiRES targets', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="compare_runs_baseline_delta"
        args={{ candidate_simulation_id: 42, baseline_simulation_id: 41 }}
        result={ok({
          outcome: 'ok',
          data: {
            found: true,
            same_environment: true,
            candidate: {
              id: 42,
              algorithm: 'MILP',
              strategy_name: 'MILP Dispatch',
              environment_id: 7,
            },
            baseline: {
              id: 41,
              algorithm: 'RULE_BASED',
              strategy_name: 'Rule Baseline',
              environment_id: 7,
            },
            metrics: {
              total_cost_eur: {
                candidate: 240,
                baseline: 300,
                delta: -60,
                delta_pct: -20,
                direction: 'lower_is_better',
                improved: true,
              },
              grid_export_kwh: {
                candidate: 140,
                baseline: 200,
                delta: -60,
                delta_pct: -30,
                direction: 'higher_is_better',
                improved: false,
              },
            },
            scorecard: {
              objectives: {
                peak_demand_delta_pct: {
                  objective: 'O5',
                  metric: 'peak_demand_kw',
                  direction: 'lower_is_better',
                  target_delta_pct: -15,
                  delta_pct: -22.2,
                  met: true,
                },
              },
              revenue_streams: { streams_separated: true },
            },
          },
        })}
      />,
    )

    expect(screen.getByText('#42 (MILP) vs baseline #41 (RULE_BASED)')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: compare_runs_baseline_delta/i }))

    expect(screen.getByText('Total cost')).toBeInTheDocument()
    expect(screen.getByText('-20%')).toBeInTheDocument()
    expect(screen.getByText('Improved')).toBeInTheDocument()
    expect(screen.getByText('Worse')).toBeInTheDocument()
    expect(screen.getByText(/O5 peak demand kw: -22\.2%/)).toBeInTheDocument()
  })

  it('renders list_study_references with datasets and references tables', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="list_study_references"
        args={{ query: 'RED III' }}
        result={ok({
          outcome: 'ok',
          data: {
            total_datasets: 1,
            total_references: 1,
            datasets: [
              {
                id: 5,
                name: 'Campus Load 2025',
                category: 'DEMAND',
                file_type: 'CSV',
                row_count: 8760,
                created_at: '2026-01-01T00:00:00Z',
              },
            ],
            references: [
              {
                id: 9,
                title: 'EU RED III Energy Sharing Study',
                ref_type: 'PAPER',
                authors: 'A. Researcher',
                year: 2025,
                doi: '10.1000/red3',
                created_at: '2026-01-01T00:00:00Z',
              },
            ],
          },
        })}
      />,
    )

    expect(screen.getByText('1 datasets · 1 references · "RED III"')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: list_study_references/i }))

    expect(screen.getByText('Campus Load 2025')).toBeInTheDocument()
    expect(screen.getByText('EU RED III Energy Sharing Study')).toBeInTheDocument()
    expect(screen.getByText('DOI: 10.1000/red3')).toBeInTheDocument()
  })

  it('tolerates malformed payloads without throwing', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <ToolView
        name="compare_runs_baseline_delta"
        args={{ candidate_simulation_id: 'not-a-number' }}
        result={ok({ outcome: 'ok', data: { found: 'yes' } })}
      />,
    )
    expect(container.querySelector('[data-slot=tool-invalid]')?.textContent).toBe('[invalid arguments]')
    await user.click(screen.getByRole('button', { name: /tool call: compare_runs_baseline_delta/i }))
    expect(container.textContent).toContain('[invalid result]')
  })
})

describe('agent read-only tools API client', () => {
  it('calls GET /api/v1/agent/tools and POST /api/v1/agent/tools/{tool}/execute via fetch', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => [
          {
            name: 'list_environments',
            description: 'List environments',
            authorization: 'auto_read',
            profiles: ['lead'],
            input_schema: { type: 'object', properties: {} },
          },
        ],
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          tool_name: 'list_environments',
          authorization: 'auto_read',
          result: { environments: [], total: 0 },
          duration_s: 0.01,
        }),
      })

    vi.stubGlobal('fetch', fetchMock)
    try {
      const tools = await listAgentTools('jwt-token')
      expect(tools).toHaveLength(1)
      expect(tools[0].name).toBe('list_environments')

      const execRes = await executeAgentReadTool('list_environments', { limit: 5 }, 'jwt-token')
      expect(execRes.tool_name).toBe('list_environments')
      expect(execRes.authorization).toBe('auto_read')

      const [secondUrl, secondInit] = fetchMock.mock.calls[1] as [string, RequestInit]
      expect(secondUrl).toContain('/api/v1/agent/tools/list_environments/execute')
      expect(secondInit.method).toBe('POST')
      expect(secondInit.body).toBe(JSON.stringify({ arguments: { limit: 5 } }))
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
