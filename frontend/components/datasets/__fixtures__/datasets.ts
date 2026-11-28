import type { Dataset, DatasetPreview } from '@/lib/api/datasets'

const pad = (n: number) => String(n).padStart(2, '0')

const base: Omit<Dataset, 'id' | 'name' | 'category' | 'file_size_bytes' | 'row_count' | 'metadata_'> = {
  description: null,
  file_type: 'CSV',
  tags: [],
  uploaded_by: 1,
  created_at: '2024-01-05T08:00:00Z',
  updated_at: '2024-01-05T08:00:00Z',
}

export const datasets: Dataset[] = [
  {
    ...base,
    id: 11,
    name: 'Amsterdam-Noord community load 2024 (15-min)',
    description: '46 households + primary school, smart-meter aggregate',
    category: 'DEMAND',
    file_size_bytes: 4_812_300,
    row_count: 35_040,
    metadata_: { columns: ['timestamp', 'load_kw', 'temperature_c'], first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 15 },
    tags: ['NL', 'community'],
    created_at: '2024-03-12T09:00:00Z',
  },
  {
    ...base,
    id: 12,
    name: 'Uppsala heat pump demand (hourly)',
    description: '12 ground-source heat pumps, Gottsunda district',
    category: 'DEMAND',
    file_size_bytes: 612_400,
    row_count: 8_760,
    metadata_: { columns: ['timestamp', 'heat_demand_kw', 'cop'], first_date: '2023-01-01', last_date: '2023-12-31', resolution_minutes: 60 },
    created_at: '2024-03-10T09:00:00Z',
  },
  {
    ...base,
    id: 14,
    name: 'Leuven PV 250 kWp generation',
    category: 'PV',
    file_size_bytes: 1_204_000,
    row_count: 8_784,
    metadata_: { columns: ['timestamp', 'pv_kw', 'irradiance_wm2'], first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 60 },
    created_at: '2024-03-08T09:00:00Z',
  },
  {
    ...base,
    id: 13,
    name: 'EPEX NL day-ahead €/MWh 2024',
    category: 'TARIFF',
    file_size_bytes: 301_900,
    row_count: 8_784,
    metadata_: { columns: ['timestamp', 'price_eur_mwh'], first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 60 },
    created_at: '2024-03-05T09:00:00Z',
  },
  {
    ...base,
    id: 15,
    name: 'KNMI Schiphol weather 2024',
    category: 'WEATHER',
    file_size_bytes: 2_104_800,
    row_count: 8_784,
    metadata_: { columns: ['timestamp', 'temperature_c', 'wind_speed_ms', 'irradiance_wm2'], first_date: '2024-01-01', last_date: '2024-12-31' },
    created_at: '2024-03-01T09:00:00Z',
  },
  ...Array.from({ length: 5 }, (_, i): Dataset => ({
    ...base,
    id: 20 + i,
    name: `Ghent Dampoort feeder ${i + 1} load (15-min)`,
    category: i === 4 ? 'OTHER' : 'DEMAND',
    file_size_bytes: 900_000 + i * 125_000,
    row_count: 35_040,
    metadata_: { columns: ['timestamp', 'feeder_kw'], first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 15 },
    created_at: `2024-02-${pad(20 - i)}T09:00:00Z`,
  })),
]

export const preview: DatasetPreview = {
  id: 11,
  name: datasets[0].name,
  columns: ['timestamp', 'load_kw', 'temperature_c'],
  rows: Array.from({ length: 48 }, (_, i) => ({
    timestamp: `2024-01-01 ${pad(Math.floor(i / 4))}:${pad((i % 4) * 15)}`,
    load_kw: (142 + 38 * Math.sin((i / 96) * 2 * Math.PI - 1.2)).toFixed(2),
    temperature_c: (3.4 + 1.8 * Math.sin((i / 96) * 2 * Math.PI - 2)).toFixed(1),
  })),
  total_rows: 35_040,
}
