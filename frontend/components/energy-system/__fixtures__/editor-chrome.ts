import type { SpatialTemplate } from '@/types/environment-metadata'
import type { LECItem } from '../lec-filter-panel'
import { LECS } from './energy-system'

/** LEC list items as the editor colours them (status tokens, cycled). */
export const LEC_ITEMS: LECItem[] = [
  ...LECS.map((lec, index) => ({
    id: lec.id,
    name: lec.name,
    building_ids: lec.building_ids,
    transformer_capacity_kw: lec.transformer_capacity_kw,
    color: index === 0 ? 'var(--status-red)' : 'var(--status-yellow)',
  })),
  {
    id: 9,
    name: 'Kattenbroek Warmtenet',
    building_ids: [201, 202, 203, 204, 205, 206, 207],
    transformer_capacity_kw: 400,
    color: 'var(--status-green)',
  },
]

export const TEMPLATES: SpatialTemplate[] = [
  {
    id: 'tpl-rowhouse',
    name: 'NL row house + PV + HP',
    category: 'building',
    created_at: '2026-08-14T10:12:00Z',
    buildings: [
      {
        building_type: 'residential',
        relative_position: { x: 0, y: 0 },
        assets: [
          { asset_type: 'SOLAR_PV', capacity_kw: 6.4 },
          { asset_type: 'HEAT_PUMP', capacity_kw: 8 },
        ],
      },
    ],
    connections: [],
  },
  {
    id: 'tpl-retail-cluster',
    name: 'Retail cluster with shared BESS',
    category: 'layout',
    created_at: '2026-09-02T15:40:00Z',
    buildings: [
      {
        building_type: 'commercial retail',
        relative_position: { x: 0, y: 0 },
        assets: [
          { asset_type: 'SOLAR_PV', capacity_kw: 150 },
          { asset_type: 'BATTERY', capacity_kw: 100, storage_kwh: 215 },
        ],
      },
      {
        building_type: 'commercial retail',
        relative_position: { x: 120, y: 0 },
        assets: [{ asset_type: 'EV_CHARGER', capacity_kw: 44 }],
      },
      {
        building_type: 'office',
        relative_position: { x: 240, y: 0 },
        assets: [{ asset_type: 'SOLAR_PV', capacity_kw: 80 }],
      },
    ],
    connections: [
      { source_index: 0, target_index: 1 },
      { source_index: 1, target_index: 2 },
    ],
  },
  {
    id: 'tpl-se-villa',
    name: 'SE villa (ground-source HP)',
    category: 'building',
    created_at: '2026-09-18T07:05:00Z',
    buildings: [
      {
        building_type: 'residential',
        relative_position: { x: 0, y: 0 },
        assets: [{ asset_type: 'HEAT_PUMP', capacity_kw: 12 }],
      },
    ],
    connections: [],
  },
]
