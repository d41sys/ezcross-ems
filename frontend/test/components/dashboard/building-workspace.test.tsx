import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi, afterEach } from 'vitest'

import { BuildingSimulationPanel, type SimulationScope } from '@/components/dashboard/building-workspace'
import type { EnvironmentRun } from '@/lib/api'
import { extractStoredSimulationRows, serializeSimulationRows } from '@/lib/environment-metadata'
import type { EnvironmentMetadata } from '@/components/energy-system/types'

vi.mock('next/navigation', () => ({
  useRouter: () => ({
    push: vi.fn(),
  }),
}))

const BUILDING_SCOPE: SimulationScope = { kind: 'building', id: 7, name: 'Block A', buildingIds: [7] }

describe('BuildingSimulationPanel', () => {
  it('renders the empty simulation panel', () => {
    render(<BuildingSimulationPanel scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization" />)

    expect(screen.getByRole('heading', { level: 2, name: 'Experiments' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New experiment' })).toBeInTheDocument()
    expect(screen.queryByText('f 2021 p1 bat 15.')).not.toBeInTheDocument()
  })

  it('opens the create scenario modal from the simulation panel and adds a row', () => {
    render(<BuildingSimulationPanel scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization" />)

    expect(screen.queryByText('new local simulation')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'New experiment' }))

    const dialog = screen.getByRole('dialog')

    expect(within(dialog).getByRole('heading', { level: 2, name: 'New experiment' })).toBeInTheDocument()

    fireEvent.change(within(dialog).getByPlaceholderText('Enter the experiment description'), {
      target: { value: 'new local simulation' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))

    expect(screen.getByText('new local simulation')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 2, name: 'New experiment' })).not.toBeInTheDocument()
  })

  it('renders simulations provided by persisted state', () => {
    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        initialRows={[
          {
            id: '1',
            description: 'saved simulation',
            year: '2025',
            isThermal: '0',
            retrofitPackage: 'basecase',
            retrofitParameters: '5.25,3.5,1.43,0.5',
            pvFactor: '1.00',
            batteryCapacity: '100.00',
            batteryScale: '1.00',
            batteryCycle: '1',
            batteryUse: '100',
            batteryRate: '100.00',
            socMin: '20.00',
            socMax: '90.00',
            socLast: '50.00',
            powerContract: '0.00',
            chargeEff: '95.00',
            dischargeEff: '95.00',
            status: 'pending',
          },
        ]}
      />,
    )

    expect(screen.getByText('saved simulation')).toBeInTheDocument()
  })

  it('shows delete only after selecting a simulation row and removes it', () => {
    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        initialRows={[
          {
            id: '1',
            description: 'saved simulation',
            year: '2025',
            isThermal: '0',
            retrofitPackage: 'basecase',
            retrofitParameters: '5.25,3.5,1.43,0.5',
            pvFactor: '1.00',
            batteryCapacity: '100.00',
            batteryScale: '1.00',
            batteryCycle: '1',
            batteryUse: '100',
            batteryRate: '100.00',
            socMin: '20.00',
            socMax: '90.00',
            socLast: '50.00',
            powerContract: '0.00',
            chargeEff: '95.00',
            dischargeEff: '95.00',
            status: 'pending',
          },
        ]}
      />,
    )

    expect(screen.queryByRole('button', { name: 'Delete experiment' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment saved simulation' }))

    expect(screen.getByRole('button', { name: 'Delete experiment' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Delete experiment' }))

    expect(screen.queryByText('saved simulation')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete experiment' })).not.toBeInTheDocument()
  })

  it('opens the run modal when clicking the run button and calls onRunSimulations on confirm', async () => {
    vi.useFakeTimers()
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[
          {
            id: '1',
            description: 'test sim',
            year: '2025',
            isThermal: '0',
            retrofitPackage: 'basecase',
            retrofitParameters: '',
            pvFactor: '1.00',
            batteryCapacity: '0.00',
            batteryScale: '1.00',
            batteryCycle: '1',
            batteryUse: '100',
            batteryRate: '100.00',
            socMin: '20.00',
            socMax: '90.00',
            socLast: '50.00',
            powerContract: '0.00',
            chargeEff: '95.00',
            dischargeEff: '95.00',
            status: 'pending',
          },
        ]}
      />,
    )

    // Select the simulation row
    fireEvent.click(screen.getByRole('button', { name: 'Select experiment test sim' }))

    // Run button becomes enabled and opens modal
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))

    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('heading', { level: 2, name: 'Run 1 Experiment' })).toBeInTheDocument()

    // Click Run inside the modal then advance past the fake 10s run delay
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }))

    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000)
    })

    vi.useRealTimers()

    expect(onRunSimulations).toHaveBeenCalledOnce()
    expect(onRunSimulations).toHaveBeenCalledWith(
      ['1'],
      expect.arrayContaining([expect.objectContaining({ id: '1', description: 'test sim' })]),
      expect.objectContaining({ algorithm: 'TROEF Building Model' }),
      expect.objectContaining({ kind: 'building', id: 7 }),
    )
  })

  it('shows running indicator while simulations are executing', async () => {
    vi.useFakeTimers()
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[
          {
            id: '1',
            description: 'running sim',
            year: '2025',
            isThermal: '0',
            retrofitPackage: 'basecase',
            retrofitParameters: '',
            pvFactor: '1.00',
            batteryCapacity: '0.00',
            batteryScale: '1.00',
            batteryCycle: '1',
            batteryUse: '100',
            batteryRate: '100.00',
            socMin: '20.00',
            socMax: '90.00',
            socLast: '50.00',
            powerContract: '0.00',
            chargeEff: '95.00',
            dischargeEff: '95.00',
            status: 'pending',
          },
        ]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment running sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    // Running state indicator is visible immediately after click (no fake 10s delay)
    expect(screen.getByText(/running 1 experiment/i)).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000)
    })

    vi.useRealTimers()
  })
})

// ─── Real run launch tests ────────────────────────────────────────────────────

/** Minimal simulation row used across real-run tests */
const MOCK_SIM_ROW = {
  id: '1',
  description: 'backend sim',
  year: '2025',
  isThermal: '0',
  retrofitPackage: 'basecase',
  retrofitParameters: '',
  pvFactor: '1.00',
  batteryCapacity: '0.00',
  batteryScale: '1.00',
  batteryCycle: '1',
  batteryUse: '100',
  batteryRate: '100.00',
  socMin: '20.00',
  socMax: '90.00',
  socLast: '50.00',
  powerContract: '0.00',
  chargeEff: '95.00',
  dischargeEff: '95.00',
  status: 'pending',
} as const

function buildEnvironmentRun(overrides: Partial<EnvironmentRun>): EnvironmentRun {
  return {
    id: 1,
    environment_id: 9,
    status: 'COMPLETED',
    algorithm: 'TROEF Building Model',
    selected_simulation_ids: ['1'],
    input_metadata_snapshot: {},
    result_summary: {
      '1': {
        kpis: { sc: 0.81, ss: 0.67, bess: 0.23, fp: 1.04, cap: 18, cost: 210.12 },
        series: {
          demand: [4, 5, 6],
          pv: [2, 3, 4],
          grid_import: [1, 1, 1],
          grid_export: [0, 0, 0],
          battery_charge: [0.5, 0.5, 0.5],
          battery_discharge: [0.2, 0.2, 0.2],
          soc: [0.45, 0.5, 0.55],
          net_load: [2, 2, 2],
        },
        hidden_fields: {},
      },
    },
    error_message: null,
    celery_task_id: null,
    started_at: '2026-04-17T09:00:00Z',
    completed_at: '2026-04-17T09:10:00Z',
    created_at: '2026-04-17T09:00:00Z',
    updated_at: '2026-04-17T09:10:00Z',
    ...overrides,
  }
}

describe('Real run launch', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('calls onRunSimulations immediately — no fake 10 s delay', async () => {
    // With real timers (no fake), onRunSimulations must be called
    // synchronously within the same event-loop turn as the Run click.
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    // onRunSimulations must already have been called — no timer advance needed
    expect(onRunSimulations).toHaveBeenCalledOnce()
    expect(onRunSimulations).toHaveBeenCalledWith(
      ['1'],
      expect.arrayContaining([expect.objectContaining({ id: '1', description: 'backend sim' })]),
      expect.objectContaining({ algorithm: 'TROEF Building Model' }),
      expect.objectContaining({ kind: 'building', id: 7 }),
    )
  })

  it('shows running indicator immediately on click', async () => {
    let resolveRun!: () => void
    const onRunSimulations = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveRun = resolve
        }),
    )

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    expect(screen.getByText(/running 1 experiment/i)).toBeInTheDocument()
    // Run button changes to "Stop following" while running
    expect(screen.getByRole('button', { name: /stop following/i })).toBeInTheDocument()

    await act(async () => {
      resolveRun()
    })
  })

  it('clears running indicator after onRunSimulations resolves', async () => {
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    // Running indicator visible immediately
    expect(screen.getByText(/running 1 experiment/i)).toBeInTheDocument()

    // Wait for the promise resolution to propagate through React
    await waitFor(() => {
      expect(screen.queryByText(/running 1 experiment/i)).not.toBeInTheDocument()
    })
  })

  it('shows error state when onRunSimulations rejects', async () => {
    const onRunSimulations = vi.fn().mockRejectedValue(new Error('Backend unavailable'))

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    await waitFor(() => {
      expect(screen.getByText(/run failed.*backend unavailable/i)).toBeInTheDocument()
    })
  })

  it('stop-following button clears running state without waiting for completion', async () => {
    vi.useFakeTimers()
    // onRunSimulations never resolves during the test
    const onRunSimulations = vi.fn(
      () => new Promise<void>(() => { /* never resolves */ }),
    )

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    expect(screen.getByText(/running 1 experiment/i)).toBeInTheDocument()

    // Click stop-following
    fireEvent.click(screen.getByRole('button', { name: /stop following/i }))

    // Running indicator should disappear immediately (UI only, backend job continues)
    expect(screen.queryByText(/running 1 experiment/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /stop following/i })).not.toBeInTheDocument()
  })

  it('passes run_id from onRunSimulations result to visualization navigation', async () => {
    const mockPush = vi.fn()
    vi.doMock('next/navigation', () => ({
      useRouter: () => ({ push: mockPush }),
    }))

    // Simulate what the environments page's handleRunSimulations does:
    // it navigates to visualization with run_id after calling createEnvironmentRun.
    const onRunSimulations = vi.fn().mockImplementation(async () => {
      mockPush('/environments/1/visualization?primary=1&run_id=42')
    })

    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        onRunSimulations={onRunSimulations}
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Select experiment backend sim' }))
    fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith(
        expect.stringContaining('run_id=42'),
      )
    })
  })

  it('shows the compact default simulation columns', () => {
    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        initialRows={[MOCK_SIM_ROW]}
      />,
    )

    expect(screen.getByText('Experiment')).toBeInTheDocument()
    expect(screen.getByText('Target')).toBeInTheDocument()
    expect(screen.getByText('Status')).toBeInTheDocument()
    expect(screen.getByText('Algorithm')).toBeInTheDocument()
    expect(screen.getByText('Run')).toBeInTheDocument()
    expect(screen.getByText('Self consumption')).toBeInTheDocument()
    expect(screen.getByText('Self sufficiency')).toBeInTheDocument()
    expect(screen.getByText('Energy cost')).toBeInTheDocument()
    expect(screen.queryByText('Retrofit Params')).not.toBeInTheDocument()
  })

  it('lists every saved run as its own row with status and KPIs, comparable for completed runs only', () => {
    render(
      <BuildingSimulationPanel
        scope={BUILDING_SCOPE} visualizationHref="/dashboard/visualization"
        initialRows={[MOCK_SIM_ROW]}
        environmentRuns={[
          buildEnvironmentRun({ id: 11, selected_simulation_ids: ['1'] }),
          buildEnvironmentRun({
            id: 12,
            status: 'FAILED',
            created_at: '2026-04-17T10:00:00Z',
            completed_at: '2026-04-17T10:03:00Z',
            selected_simulation_ids: ['1'],
            result_summary: null,
            error_message: 'solver error',
          }),
        ]}
      />,
    )

    expect(screen.getByRole('button', { name: 'Select experiment backend sim (run 11)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Select experiment backend sim (run 12)' })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /compare run 11/i })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /compare run 12/i })).not.toBeInTheDocument()
    expect(screen.getAllByText('Failed')).toHaveLength(1)
    expect(screen.getByText('81.0%')).toBeInTheDocument()
    expect(screen.getByText('67.0%')).toBeInTheDocument()
    expect(screen.getByText('210')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /toggle details for backend sim \(run 12\)/i }))
    expect(screen.getByText(/solver error/i)).toBeInTheDocument()
  })
})

describe('Simulation rows metadata round-trip', () => {
  it('preserves hidden TROEF fields when simulation rows round-trip through metadata', () => {
    const environment = {
      metadata: {
        simulation_rows: [
          {
            id: '1',
            description: 'saved simulation',
            year: '2025',
            isThermal: '0',
            retrofitPackage: 'basecase',
            retrofitParameters: '5.25,3.5,1.43,0.5',
            pvFactor: '1.00',
            batteryCapacity: '100.00',
            batteryScale: '1.00',
            batteryCycle: '1',
            batteryUse: '100',
            batteryRate: '100.00',
            socMin: '20.00',
            socMax: '90.00',
            socLast: '50.00',
            powerContract: '0.00',
            chargeEff: '95.00',
            dischargeEff: '95.00',
            status: 'pending',
            batteryRamp: '0.30',
            socInit: '50.00',
            weatherStation: 'Eindhoven Airport',
          },
        ],
      },
    } as const

    const rows = extractStoredSimulationRows(environment as never)

    expect(rows[0].batteryRamp).toBe('0.30')
    expect(rows[0].socInit).toBe('50.00')
    expect(rows[0].weatherStation).toBe('Eindhoven Airport')

    const serialized = serializeSimulationRows(rows)

    expect(serialized[0].batteryRamp).toBe('0.30')
    expect(serialized[0].socInit).toBe('50.00')
    expect(serialized[0].weatherStation).toBe('Eindhoven Airport')
  })
})

describe('EnvironmentMetadata round-trip', () => {
  it('preserves all TROEF fields through JSON serialization', () => {
    const metadata: EnvironmentMetadata = {
      building_info: {
        name: 'Test Building',
        groupBuildingId: 'GRP-001',
        address: '1 Energy St',
        useThermalDemand: false,
        parameterFileName: 'params.csv',
        weatherAddress: 'Amsterdam',
        retrofitPackage: 'none',
        retrofitParameters: '{}',
      },
      canvas_state: {
        hasPv: true,
        hasBess: true,
        hasHeatPump: false,
        hasBoiler: false,
        nodeStates: {},
        nodePositions: {},
      },
      asset_files: {
        electricity_demand_csv: {
          fileName: 'demand.csv',
          filePath: '/uploads/1_demand.csv',
        },
      },
      simulation_rows: [
        {
          id: 'row-1',
          label: 'Scenario A',
          pvFactor: 1.0,
          batFactor: 1.0,
          batCycle: 300,
          socMax: 0.9,
          socMin: 0.1,
          socLast: 0.5,
          simPowerUse: 5,
          simPowerContract: 10,
          batCap: 10,
          batLimRate: 5,
          batChEff: 0.95,
          batDischEff: 0.95,
          batSocInit: 0.5,
          batRamp: 1.0,
        },
      ],
      visualization_run: {
        algorithm: 'milp',
        selectedKpis: ['SC', 'SS'],
        runId: 42,
      },
      troef_results: {
        bySimulationId: {
          'row-1': {
            sc: 0.8,
            ss: 0.7,
            bess: 0.6,
            fp: 0.5,
            cap: 10,
            cost: 500,
            algorithm: 'milp',
            completedAt: '2026-04-14T12:00:00Z',
          },
        },
      },
    }

    const serialized = JSON.stringify(metadata)
    const parsed: EnvironmentMetadata = JSON.parse(serialized)

    expect(parsed.building_info?.name).toBe('Test Building')
    expect(parsed.building_info?.groupBuildingId).toBe('GRP-001')
    expect(parsed.building_info?.useThermalDemand).toBe(false)

    expect(parsed.canvas_state?.hasPv).toBe(true)
    expect(parsed.canvas_state?.hasBess).toBe(true)

    expect(parsed.asset_files?.electricity_demand_csv?.fileName).toBe('demand.csv')
    expect(parsed.asset_files?.electricity_demand_csv?.filePath).toBe('/uploads/1_demand.csv')

    expect(parsed.simulation_rows?.[0]?.id).toBe('row-1')
    expect(parsed.simulation_rows?.[0]?.pvFactor).toBe(1.0)
    expect(parsed.simulation_rows?.[0]?.batSocInit).toBe(0.5)
    expect(parsed.simulation_rows?.[0]?.batRamp).toBe(1.0)

    expect(parsed.visualization_run?.algorithm).toBe('milp')
    expect(parsed.visualization_run?.runId).toBe(42)
    expect(parsed.visualization_run?.selectedKpis).toEqual(['SC', 'SS'])

    expect(parsed.troef_results?.bySimulationId['row-1']?.sc).toBe(0.8)
    expect(parsed.troef_results?.bySimulationId['row-1']?.ss).toBe(0.7)
    expect(parsed.troef_results?.bySimulationId['row-1']?.algorithm).toBe('milp')
    expect(parsed.troef_results?.bySimulationId['row-1']?.completedAt).toBe('2026-04-14T12:00:00Z')
  })
})

describe('Experiment targets', () => {
  const OTHER_BUILDING_SCOPE: SimulationScope = { kind: 'building', id: 8, name: 'Block B', buildingIds: [8] }
  const COMMUNITY_SCOPE: SimulationScope = { kind: 'community', id: 7, name: 'Solar Street', buildingIds: [7, 8] }
  const OPTIONS = [BUILDING_SCOPE, OTHER_BUILDING_SCOPE, COMMUNITY_SCOPE]
  const rowOf = (id: string, description: string, extra: Record<string, unknown> = {}) => ({
    ...MOCK_SIM_ROW,
    id,
    description,
    ...extra,
  })
  const rows = [
    rowOf('1', 'own building', { scopeKind: 'building', scopeId: 7 }),
    rowOf('2', 'other building', { scopeKind: 'building', scopeId: 8 }),
    rowOf('3', 'legacy other building', { buildingId: 8 }),
    rowOf('4', 'legacy unassigned'),
    rowOf('5', 'own community', { scopeKind: 'community', scopeId: 7 }),
  ]
  const renderPanel = (props: Partial<React.ComponentProps<typeof BuildingSimulationPanel>> = {}) =>
    render(<BuildingSimulationPanel scopeOptions={OPTIONS} visualizationHref="/v" initialRows={rows} {...props} />)
  const rowButton = (name: string) => screen.getByRole('button', { name: `Select experiment ${name}` })

  it('lists every row with its own target, whatever the default target', () => {
    renderPanel({ scope: BUILDING_SCOPE })

    expect(within(rowButton('own building')).getByText('Block A')).toBeInTheDocument()
    expect(within(rowButton('other building')).getByText('Block B')).toBeInTheDocument()
    expect(within(rowButton('legacy other building')).getByText('Block B')).toBeInTheDocument()
    // Same numeric id as the first building, but a community is a different target.
    expect(within(rowButton('own community')).getByText('Solar Street')).toBeInTheDocument()
    expect(within(rowButton('own community')).getByText('Community · 2 buildings')).toBeInTheDocument()
    expect(within(rowButton('legacy unassigned')).getByText('Unassigned')).toBeInTheDocument()
  })

  it('does not dispatch a selection that spans several targets', () => {
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)
    renderPanel({ onRunSimulations })

    fireEvent.click(rowButton('own building'))
    fireEvent.click(rowButton('own community'))

    expect(screen.getByText(/target different places/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /run 2 experiments/i })).toBeDisabled()
    expect(onRunSimulations).not.toHaveBeenCalled()
  })

  it('does not run an experiment without a target of this site', () => {
    renderPanel()

    fireEvent.click(rowButton('legacy unassigned'))

    expect(screen.getByText(/choose a building or community for “legacy unassigned”/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /run 1 experiment/i })).toBeDisabled()
  })

  it('asks for a building instead of creating experiments when the site has no target', () => {
    render(<BuildingSimulationPanel visualizationHref="/v" initialRows={rows} />)

    expect(screen.getByText('No building or community yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New experiment' })).toBeDisabled()
  })

  it('stamps new rows with the default target and keeps the rows of other targets when saving', () => {
    const onRowsChange = vi.fn()
    const onScopeChange = vi.fn()
    renderPanel({ scope: OTHER_BUILDING_SCOPE, onRowsChange, onScopeChange })

    fireEvent.click(screen.getByRole('button', { name: 'New experiment' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByPlaceholderText('Enter the experiment description'), {
      target: { value: 'fresh' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))

    const saved = onRowsChange.mock.calls.at(-1)?.[0] as Array<Record<string, unknown>>
    expect(saved).toHaveLength(rows.length + 1)
    expect(saved.find((row) => row.description === 'fresh')).toMatchObject({
      id: '6',
      scopeKind: 'building',
      scopeId: 8,
      scopeName: 'Block B',
    })
    expect(saved.find((row) => row.description === 'own building')).toMatchObject({ scopeId: 7 })
    expect(onScopeChange).toHaveBeenCalledWith(OTHER_BUILDING_SCOPE)
  })

  it('fills in the newest year all buildings of a community have demand for', async () => {
    const onRowsChange = vi.fn()
    const years: Record<number, number[]> = { 7: [2024, 2027], 8: [2024] }
    const loadProfiles = async (id: number) => years[id].map((year) => ({ kind: 'demand' as const, year, row_count: 8760 }))
    renderPanel({ scope: COMMUNITY_SCOPE, onRowsChange, loadProfiles })

    fireEvent.click(screen.getByRole('button', { name: 'New experiment' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Create' })).toBeDisabled()
    await waitFor(() => expect(within(dialog).getByRole('combobox', { name: 'Year' })).toHaveTextContent('2024'))
    expect(within(dialog).getByRole('textbox', { name: /pv factor/i })).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))

    expect(onRowsChange.mock.calls.at(-1)?.[0]).toContainEqual(expect.objectContaining({ year: '2024', scopeId: 7 }))
  })

  it('says which buildings stop a community run when they share no year', async () => {
    const years: Record<number, number[]> = { 7: [2025], 8: [2024] }
    renderPanel({
      scope: COMMUNITY_SCOPE,
      loadProfiles: async (id) => years[id].map((year) => ({ kind: 'demand' as const, year, row_count: 8760 })),
    })

    fireEvent.click(screen.getByRole('button', { name: 'New experiment' }))

    expect(await screen.findByText(/No year has demand data for every building: Block A \(has 2025\), Block B \(has 2024\)/)).toBeInTheDocument()
  })

  it('shows each run with the target it executed on, independent of the experiment', () => {
    renderPanel({
      initialRows: [rowOf('1', 'own building', { scopeKind: 'building', scopeId: 7 })],
      environmentRuns: [
        buildEnvironmentRun({ id: 21, selected_simulation_ids: ['1'], input_metadata_snapshot: { scope: BUILDING_SCOPE } }),
        buildEnvironmentRun({
          id: 22,
          created_at: '2026-04-18T09:00:00Z',
          selected_simulation_ids: ['1'],
          input_metadata_snapshot: { scope: OTHER_BUILDING_SCOPE },
        }),
      ],
    })

    expect(within(rowButton('own building (run 21)')).getByText('Block A')).toBeInTheDocument()
    expect(within(rowButton('own building (run 22)')).getByText('Block B')).toBeInTheDocument()
    expect(screen.getByText('2 runs', { exact: false })).toBeInTheDocument()
  })

  it('runs a community with the community algorithm and a building with a building algorithm', async () => {
    const onRunSimulations = vi.fn().mockResolvedValue(undefined)
    const runSelected = async (name: string, scopeOptions: SimulationScope[]) => {
      const { unmount } = renderPanel({
        scopeOptions,
        initialRunConfig: { algorithm: 'TROEF LEC Model', selectedKpis: ['SC'] },
        onRunSimulations,
      })
      fireEvent.click(rowButton(name))
      fireEvent.click(screen.getByRole('button', { name: /run 1 experiment/i }))
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Run' }))
      await waitFor(() => expect(onRunSimulations).toHaveBeenCalled())
      unmount()
    }

    await runSelected('own community', OPTIONS)
    expect(onRunSimulations).toHaveBeenLastCalledWith(
      ['5'],
      expect.any(Array),
      expect.objectContaining({ algorithm: 'TROEF LEC Model' }),
      COMMUNITY_SCOPE,
    )

    // A site with one building adopts its unassigned legacy rows when they run.
    await runSelected('legacy unassigned', [BUILDING_SCOPE, COMMUNITY_SCOPE])
    const [ids, sentRows, config, scope] = onRunSimulations.mock.lastCall as [
      string[],
      Array<Record<string, unknown>>,
      { algorithm: string },
      SimulationScope,
    ]
    expect(ids).toEqual(['4'])
    expect(config.algorithm).toBe('TROEF Building Model')
    expect(scope).toBe(BUILDING_SCOPE)
    expect(sentRows.find((row) => row.id === '4')).toMatchObject({ scopeKind: 'building', scopeId: 7 })
    expect(sentRows.find((row) => row.id === '2')).toMatchObject({ scopeId: 8 })
  })
})
