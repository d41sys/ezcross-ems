import type {
  DatasetRead,
  DatasetReadWithPreview,
  ReferenceRead,
  SimulationRunLibraryRead,
} from '@/lib/api'

export const WORKSPACE_ID = 1

const datasets: DatasetRead[] = [
  {
    id: 11,
    workspace_id: WORKSPACE_ID,
    name: 'Amsterdam-Noord LEC — electricity demand 2025 (15 min)',
    file_type: 'CSV',
    category: 'DEMAND',
    file_path: 'library/1/ams-noord-demand-2025.csv',
    file_size_bytes: 2_874_112,
    row_count: 35_040,
    tags: ['NL', 'residential', '15-min'],
    metadata_: null,
    uploaded_by: 1,
    created_at: '2026-03-04T09:12:00Z',
  },
  {
    id: 12,
    workspace_id: WORKSPACE_ID,
    name: 'Uppsala Solby — PV 280 kWp yield',
    file_type: 'EXCEL',
    category: 'PV',
    file_path: 'library/1/uppsala-pv.xlsx',
    file_size_bytes: 512_400,
    row_count: 8_760,
    tags: ['SE', 'pv'],
    metadata_: null,
    uploaded_by: 1,
    created_at: '2026-04-18T14:40:00Z',
  },
  {
    id: 13,
    workspace_id: WORKSPACE_ID,
    name: 'EPEX day-ahead BE 2025',
    file_type: 'JSON',
    category: 'TARIFF',
    file_path: 'library/1/epex-be-2025.json',
    file_size_bytes: 188_220,
    row_count: 8_760,
    tags: ['BE', 'market', 'day-ahead', 'EPEX'],
    metadata_: null,
    uploaded_by: 2,
    created_at: '2026-05-02T07:05:00Z',
  },
  {
    id: 14,
    workspace_id: WORKSPACE_ID,
    name: 'KNMI De Bilt weather 2025',
    file_type: 'CSV',
    category: 'WEATHER',
    file_path: 'library/1/knmi-debilt-2025.csv',
    file_size_bytes: 1_040_300,
    row_count: null,
    tags: [],
    metadata_: null,
    uploaded_by: 1,
    created_at: '2026-06-11T16:22:00Z',
  },
]

const datasetPreview: DatasetReadWithPreview = {
  ...datasets[0],
  preview_columns: ['timestamp', 'building_id', 'load_kw', 'pv_kw', 'grid_import_kw'],
  preview_rows: [
    ['2025-01-01T00:00:00Z', 'AMS-A1', 212.4, 0, 212.4],
    ['2025-01-01T00:15:00Z', 'AMS-A1', 205.9, 0, 205.9],
    ['2025-01-01T00:30:00Z', 'AMS-A1', 198.1, 0, 198.1],
    ['2025-01-01T00:45:00Z', 'AMS-A1', 193.7, 0, 193.7],
    ['2025-01-01T01:00:00Z', 'AMS-A1', 188.2, 0, 188.2],
  ],
}

const references: ReferenceRead[] = [
  {
    id: 21,
    workspace_id: WORKSPACE_ID,
    name: 'Peak shaving with community batteries in Dutch LV grids',
    ref_type: 'PAPER',
    url: 'https://doi.org/10.1016/j.apenergy.2025.123456',
    file_path: null,
    authors: 'de Vries, Jansen, Bakker',
    year: 2025,
    doi: '10.1016/j.apenergy.2025.123456',
    tags: ['BESS', 'NL', 'peak shaving'],
    description: 'Evaluates MILP vs rule-based dispatch for a 1 MWh community BESS behind a 630 kW transformer.',
    uploaded_by: 1,
    created_at: '2026-02-14T10:00:00Z',
  },
  {
    id: 22,
    workspace_id: WORKSPACE_ID,
    name: 'Svenska kraftnät — FCR-D market report Q2 2026',
    ref_type: 'REPORT',
    url: null,
    file_path: 'library/1/svk-fcr-d-q2.pdf',
    authors: 'Svenska kraftnät',
    year: 2026,
    doi: null,
    tags: ['SE', 'FCR-D', 'ancillary', 'market', 'TSO'],
    description: null,
    uploaded_by: 2,
    created_at: '2026-07-21T08:30:00Z',
  },
  {
    id: 23,
    workspace_id: WORKSPACE_ID,
    name: 'Elia — Belgian flexibility service catalogue',
    ref_type: 'LINK',
    url: 'https://www.elia.be/en/electricity-market-and-system',
    file_path: null,
    authors: null,
    year: null,
    doi: null,
    tags: ['BE'],
    description: 'Overview of mFRR, aFRR and strategic reserve products.',
    uploaded_by: 1,
    created_at: '2026-08-03T12:15:00Z',
  },
  {
    id: 24,
    workspace_id: WORKSPACE_ID,
    name: 'Heat pump comfort band assumptions',
    ref_type: 'NOTE',
    url: null,
    file_path: null,
    authors: null,
    year: null,
    doi: null,
    tags: [],
    description: '±1.5 °C around 20.5 °C set-point; pre-heating allowed up to 2 h before evening peak.',
    uploaded_by: 1,
    created_at: '2026-09-01T09:45:00Z',
  },
]

const simulations: SimulationRunLibraryRead[] = [
  { id: 1040, workspace_id: WORKSPACE_ID, environment_id: 12, environment_name: 'Amsterdam-Noord LEC', algorithm: 'MILP', status: 'completed', created_at: '2026-09-20T08:00:00Z', completed_at: '2026-09-20T08:04:31Z' },
  { id: 1041, workspace_id: WORKSPACE_ID, environment_id: 12, environment_name: 'Amsterdam-Noord LEC', algorithm: 'RBC', status: 'completed', created_at: '2026-09-20T08:05:00Z', completed_at: '2026-09-20T08:05:42Z' },
  { id: 1042, workspace_id: WORKSPACE_ID, environment_id: 15, environment_name: 'Uppsala Solby', algorithm: 'MPC', status: 'running', created_at: '2026-09-22T13:10:00Z', completed_at: null },
  { id: 1043, workspace_id: WORKSPACE_ID, environment_id: 18, environment_name: 'Gent Energiehaven', algorithm: 'SAC', status: 'failed', created_at: '2026-09-21T22:00:00Z', completed_at: '2026-09-22T01:12:09Z' },
]

/** Routes list + detail requests for the datasets endpoint. */
function datasetsApi(list: DatasetRead[]) {
  return (url: string) => (/\/library\/datasets\/\d+/.test(url) ? datasetPreview : list)
}

export const libraryMockApi = {
  '/library/datasets': datasetsApi(datasets),
  '/library/references': references,
  '/library/simulations': simulations,
}

export const emptyLibraryMockApi = {
  '/library/datasets': [],
  '/library/references': [],
  '/library/simulations': [],
}
