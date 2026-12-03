import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { fn, userEvent, within } from 'storybook/test'
import type { Asset, LEC } from '@/lib/api/environments'
import { useEnvironmentEditorStore } from '@/stores/environment-editor-store'
import { LecDetailDialog } from './lec-detail-dialog'
import { asset, assetParameters, buildingProfiles, ENV_ID, makeBuilding } from '../building-panel/__fixtures__/building'

const buildings = [
  makeBuilding(3, 'Residential block A', 'RESIDENTIAL', 6400, { is_energy_hub: true }),
  makeBuilding(4, 'Residential block B', 'RESIDENTIAL', 5900),
  makeBuilding(5, 'School De Regenboog', 'EDUCATION', 3100),
  makeBuilding(9, 'Sports hall (other LEC)', 'SPORTS', 2200),
]

const assetsByBuilding: Record<number, Asset[]> = {
  3: [asset(101, 'SOLAR_PV', 'Rooftop PV', 180, 3), asset(102, 'BATTERY', 'Community BESS', 250, 3, { storage_kwh: 500 })],
  4: [asset(104, 'HEAT_PUMP', 'Heat pump', 90, 4)],
  5: [],
}

const lec: LEC = {
  id: 7,
  name: 'Amsterdam-Noord LEC',
  description: 'Renewable energy community sharing a 630 kW transformer.',
  transformer_capacity_kw: 630,
  topologies: {},
  environment_id: ENV_ID,
  building_ids: [3, 4, 5],
  created_at: '2026-01-10T09:00:00Z',
  updated_at: '2026-09-20T15:30:00Z',
}

const lecParameters = { parameters: { 'lec.type': 'REC', 'lec.transformer_kw': 630, 'lec.tariff_zone': 'NL-1' } }

const mockApi = {
  '/lecs/7/parameters': lecParameters,
  '/assets/': assetParameters,
  '/buildings/': (url: string) => (url.includes('/profiles') ? buildingProfiles : []),
  [`/environments/${ENV_ID}/buildings`]: buildings,
  '/assets?building_id=': (url: string) => assetsByBuilding[Number(new URL(url, window.location.origin).searchParams.get('building_id'))] ?? [],
}

const meta: Meta<typeof LecDetailDialog> = {
  title: 'Features/LecPanel',
  component: LecDetailDialog,
  args: { lec, envId: ENV_ID, token: 'storybook-token', onClose: fn(), onLecUpdated: fn() },
  parameters: { mockApi },
  beforeEach: () => {
    useEnvironmentEditorStore.setState({ selectedBuildingId: null })
    return () => useEnvironmentEditorStore.setState({ selectedBuildingId: null })
  },
}

export default meta
type Story = StoryObj<typeof LecDetailDialog>

export const Overview: Story = {}

export const Parameters: Story = {
  play: async () => {
    await userEvent.click(await within(document.body).findByRole('tab', { name: /parameters/i }))
  },
}

export const AddBuildingForm: Story = {
  play: async () => {
    await userEvent.click(await within(document.body).findByRole('button', { name: /add building/i }))
  },
}

export const NoBuildings: Story = {
  args: { lec: { ...lec, building_ids: [] } },
}
