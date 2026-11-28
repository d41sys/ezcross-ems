import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Treemap, type TreemapGroup } from './treemap'

const meta: Meta<typeof Treemap> = {
  title: 'Charts/Treemap',
  component: Treemap,
  parameters: { layout: 'padded' },
}

export default meta
type Story = StoryObj<typeof Treemap>

const ANNUAL_ENERGY: TreemapGroup[] = [
  {
    name: 'Eindhoven (NL)',
    tone: 'brand',
    items: [
      { id: 'nl-pv', name: 'Rooftop PV 1,240 kWp', value: 1184, tone: 'pv' },
      { id: 'nl-hp', name: 'Heat pumps (180 units)', value: 642, tone: 'heat-pump' },
      { id: 'nl-bess', name: 'BESS throughput', value: 318, tone: 'bess' },
      { id: 'nl-ev', name: 'EV charging', value: 146, tone: 'demand' },
    ],
  },
  {
    name: 'Gent (BE)',
    tone: 'bess',
    items: [
      { id: 'be-pv', name: 'Carport PV 620 kWp', value: 548, tone: 'pv' },
      { id: 'be-boiler', name: 'Gas boiler backup', value: 212, tone: 'boiler' },
      { id: 'be-bess', name: 'BESS throughput', value: 164, tone: 'bess' },
    ],
  },
  {
    name: 'Uppsala (SE3)',
    tone: 'grid',
    items: [
      { id: 'se-hp', name: 'District heat pumps', value: 488, tone: 'heat-pump' },
      { id: 'se-grid', name: 'Grid import', value: 301, tone: 'grid' },
      { id: 'se-pv', name: 'Ground-mount PV', value: 96, tone: 'pv' },
      { id: 'se-ev', name: 'EV fleet', value: 22, tone: 'demand' },
    ],
  },
]

const mwh = (v: number) => v.toLocaleString('en-US')

export const AnnualEnergyBySite: Story = {
  render: () => (
    <div className="max-w-3xl">
      <Treemap
        caption="Annual energy by asset type"
        description="MWh per site, 2025 scenario"
        groups={ANNUAL_ENERGY}
        unit="MWh"
        valueFormatter={mwh}
      />
    </div>
  ),
}

export const NarrowContainer: Story = {
  render: () => (
    <div className="w-[280px] border border-dashed border-(--border-subtle) p-3">
      <Treemap caption="Annual energy" groups={ANNUAL_ENERGY} unit="MWh" valueFormatter={mwh} heightClassName="h-64" />
    </div>
  ),
}

export const SingleSiteFlat: Story = {
  render: () => (
    <div className="max-w-xl">
      <Treemap caption="Eindhoven (NL) · MWh" items={ANNUAL_ENERGY[0].items} unit="MWh" valueFormatter={mwh} />
    </div>
  ),
}
