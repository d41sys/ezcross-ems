import { describe, expect, it, vi, beforeEach } from 'vitest'
import type * as LibApi from '@/lib/api'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import type { SimulationRecord } from '@/components/simulations/simulations-table'
import { SimulationsTable } from '@/components/simulations/simulations-table'
import { SimulationsFormDialog } from '@/components/simulations/simulations-form-dialog'
import { ReferencesTab } from '@/components/library/references-tab'
import { SimulationsTab } from '@/components/library/simulations-tab'
import { DatasetsTab } from '@/components/library/datasets-tab'
import { LibraryClient } from '@/components/library/library-client'
import * as api from '@/lib/api'

let mockActiveWorkspaceId: number | null = 1

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => ({
    activeWorkspaceId: mockActiveWorkspaceId,
    setActiveWorkspace: (id: number | null) => {
      mockActiveWorkspaceId = id
    },
  }),
}))

vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof LibApi>('@/lib/api')
  return {
    ...actual,
    getLibrarySimulations: vi.fn(),
    getLibraryDatasets: vi.fn(),
    deleteLibraryDataset: vi.fn(),
    getLibraryReferences: vi.fn(),
    createLibraryReference: vi.fn(),
    deleteLibraryReference: vi.fn(),
    apiFetch: vi.fn(),
  }
})

const MOCK_SIMULATIONS: SimulationRecord[] = [
  {
    id: 1,
    name: 'Amsterdam Baseline',
    status: 'COMPLETED',
    algorithm: 'RULE_BASED',
    pvFactor: 1.0,
    bessFactor: 1.0,
    horizonHours: 24,
    selfConsumption: 0.75,
    selfSufficiency: 0.5,
    createdAt: '2026-06-01T10:00:00Z',
    completedAt: '2026-06-01T10:02:00Z',
    viewHref: '/environments/5/visualization',
  },
  {
    id: 2,
    name: 'Uppsala Heat Pump',
    status: 'RUNNING',
    algorithm: 'MILP',
    pvFactor: 1.5,
    bessFactor: 2.0,
    horizonHours: 48,
    createdAt: '2026-06-02T10:00:00Z',
  },
]

describe('SimulationsTable', () => {
  it('renders simulation records in table view by default', () => {
    render(<SimulationsTable simulations={MOCK_SIMULATIONS} />)

    expect(screen.getByText('Amsterdam Baseline')).toBeTruthy()
    expect(screen.getByText('Uppsala Heat Pump')).toBeTruthy()
    expect(screen.getByText('RULE_BASED')).toBeTruthy()
    expect(screen.getByText('MILP')).toBeTruthy()
  })

  it('filters simulations by search query', async () => {
    render(<SimulationsTable simulations={MOCK_SIMULATIONS} />)

    const searchInput = screen.getByLabelText('Search experiments')
    fireEvent.change(searchInput, { target: { value: 'Amsterdam' } })

    expect(screen.getByText('Amsterdam Baseline')).toBeTruthy()
    expect(screen.queryByText('Uppsala Heat Pump')).toBeNull()
  })

  it('switches between table and grid views', async () => {
    render(<SimulationsTable simulations={MOCK_SIMULATIONS} />)

    const gridBtn = screen.getByLabelText('Grid view')
    fireEvent.click(gridBtn)

    expect(screen.getByRole('list', { name: 'Experiments cards' })).toBeTruthy()
    expect(screen.getByText('Amsterdam Baseline')).toBeTruthy()

    const tableBtn = screen.getByLabelText('Table view')
    fireEvent.click(tableBtn)

    expect(screen.getByRole('table', { name: 'Experiments table' })).toBeTruthy()
  })

  it('displays empty state when list is empty', () => {
    render(
      <SimulationsTable
        simulations={[]}
        emptyTitle="No simulations found"
        emptyDescription="Please run a simulation."
      />,
    )

    expect(screen.getByText('No simulations found')).toBeTruthy()
    expect(screen.getByText('Please run a simulation.')).toBeTruthy()
  })
})

describe('SimulationsFormDialog', () => {
  it('renders form controls with labels and units', () => {
    render(
      <SimulationsFormDialog
        envId={5}
        scenarios={[{ id: 10, name: 'Scenario A', environment_id: 5, created_at: '', updated_at: '' }]}
        token="test-token"
        onClose={vi.fn()}
        onCreated={vi.fn()}
      />,
    )

    expect(screen.getByText('New experiment')).toBeTruthy()
    expect(screen.getByLabelText('PV factor')).toBeTruthy()
    expect(screen.getByLabelText('Battery factor')).toBeTruthy()
    expect(screen.getByLabelText('Horizon hours')).toBeTruthy()
  })
})

describe('ReferencesTab', () => {
  beforeEach(() => {
    vi.mocked(api.getLibraryReferences).mockResolvedValue([
      {
        id: 1,
        workspace_id: 1,
        name: 'EN 15232 Standard',
        ref_type: 'PAPER',
        url: 'https://example.com/standard',
        file_path: null,
        authors: 'CEN',
        year: 2022,
        doi: null,
        tags: ['standard', 'HVAC'],
        description: 'Standard for building automation',
        uploaded_by: 1,
        created_at: '2026-05-01T12:00:00Z',
      },
    ])
  })

  it('fetches and displays references', async () => {
    render(<ReferencesTab token="test-token" workspaceId={1} />)

    await waitFor(() => {
      expect(screen.getByText('EN 15232 Standard')).toBeTruthy()
    })
    expect(screen.getByText('Paper')).toBeTruthy()
    expect(screen.getByText('CEN')).toBeTruthy()
  })

  it('opens add reference dialog when Add Reference is clicked', async () => {
    render(<ReferencesTab token="test-token" workspaceId={1} />)

    await waitFor(() => {
      expect(screen.getByText('EN 15232 Standard')).toBeTruthy()
    })

    const addBtn = screen.getByRole('button', { name: /add reference/i })
    fireEvent.click(addBtn)

    expect(screen.getByRole('heading', { name: 'Add reference' })).toBeTruthy()
  })

  it('opens an idle, empty form again after a reference was added', async () => {
    vi.mocked(api.createLibraryReference).mockResolvedValue({
      id: 2,
      workspace_id: 1,
      name: 'IEA heat pump report',
      ref_type: 'PAPER',
      url: null,
      file_path: null,
      authors: null,
      year: null,
      doi: null,
      tags: [],
      description: null,
      uploaded_by: 1,
      created_at: '2026-05-02T12:00:00Z',
    })
    render(<ReferencesTab token="test-token" workspaceId={1} />)
    await screen.findByText('EN 15232 Standard')

    fireEvent.click(screen.getByRole('button', { name: /add reference/i }))
    fireEvent.change(screen.getByRole('textbox', { name: /^name/i }), {
      target: { value: 'IEA heat pump report' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save reference' }))
    await screen.findByText('IEA heat pump report')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    // A second reference must be addable: the form is empty and its buttons are not stuck in the pending state.
    fireEvent.click(screen.getByRole('button', { name: /add reference/i }))
    expect(screen.getByRole('textbox', { name: /^name/i })).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Save reference' })).toBeEnabled()
  })

  it('offers no open link for a file-only reference, which the API cannot serve', async () => {
    vi.mocked(api.getLibraryReferences).mockResolvedValue([
      {
        id: 3,
        workspace_id: 1,
        name: 'Scanned grid code',
        ref_type: 'REPORT',
        url: null,
        file_path: 'library/1/grid-code.pdf',
        authors: null,
        year: null,
        doi: null,
        tags: [],
        description: null,
        uploaded_by: 1,
        created_at: '2026-05-03T12:00:00Z',
      },
    ])
    render(<ReferencesTab token="test-token" workspaceId={1} />)
    await screen.findByText('Scanned grid code')

    expect(screen.queryByRole('link', { name: /open link for scanned grid code/i })).not.toBeInTheDocument()
  })
})

describe('SimulationsTab', () => {
  it('links each library run to that run in its environment monitoring view', async () => {
    vi.mocked(api.getLibrarySimulations).mockResolvedValue([
      {
        id: 42,
        workspace_id: 1,
        environment_id: 5,
        environment_name: 'Amsterdam Noord',
        algorithm: 'MILP',
        status: 'COMPLETED',
        created_at: '2026-06-01T10:00:00Z',
        completed_at: '2026-06-01T10:02:00Z',
      },
    ])
    render(<SimulationsTab token="test-token" workspaceId={1} />)

    const [link] = await screen.findAllByRole('link', { name: /view results/i })
    expect(link).toHaveAttribute('href', '/environments/5/visualization?run_id=42')
  })
})

describe('DatasetsTab', () => {
  beforeEach(() => {
    vi.mocked(api.getLibraryDatasets).mockResolvedValue([
      {
        id: 101,
        workspace_id: 1,
        name: 'amsterdam_weather.csv',
        file_type: 'CSV',
        category: 'WEATHER',
        file_path: '/files/101.csv',
        file_size_bytes: 54000,
        row_count: 8760,
        tags: ['weather', '2024'],
        metadata_: null,
        uploaded_by: 1,
        created_at: '2026-05-01T12:00:00Z',
      },
    ])
  })

  it('fetches dataset records and puts Upload Dataset in the toolbar', async () => {
    render(<DatasetsTab token="test-token" workspaceId={1} />)

    await waitFor(() => {
      expect(screen.getByText('amsterdam_weather.csv')).toBeTruthy()
    })
    const toolbar = screen.getByRole('group', { name: 'Dataset filters' })
    expect(within(toolbar).getByRole('button', { name: /upload dataset/i })).toBeTruthy()
  })
})

describe('LibraryClient', () => {
  it('renders NoWorkspaceBanner when activeWorkspaceId is null', () => {
    mockActiveWorkspaceId = null
    render(<LibraryClient token="test-token" />)

    expect(screen.getByText('No workspace selected')).toBeTruthy()
  })

  it('renders tabs when workspace is active', () => {
    mockActiveWorkspaceId = 1
    render(<LibraryClient token="test-token" />)

    expect(screen.getByRole('tab', { name: /experiments/i })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /datasets/i })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /references/i })).toBeTruthy()
  })
})
