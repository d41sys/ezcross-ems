import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { BarList } from './bar-list'

const meta: Meta<typeof BarList> = {
  title: 'Charts/BarList',
  component: BarList,
  parameters: { layout: 'padded' },
}

export default meta
type Story = StoryObj<typeof BarList>

const SELF_CONSUMPTION = [
  { name: 'De Kwekerij — school (NL)', value: 82.4, highlighted: true },
  { name: 'Sportpark Zuid clubhouse', value: 71.9 },
  { name: 'Residential block A (48 households, heat pumps)', value: 63.2 },
  { name: 'Library & community hall', value: 54.7 },
  { name: 'Supermarket rooftop PV 310 kWp', value: 38.1 },
]

const percent = (value: number) => `${value.toFixed(1)} %`

export const SelfConsumptionPerMember: Story = {
  render: () => (
    <div className="max-w-md">
      <BarList
        caption="Self-consumption per LEC member"
        description="Share of on-site PV used locally, 2025"
        data={SELF_CONSUMPTION}
        max={100}
        valueFormatter={percent}
      />
    </div>
  ),
}

export const NarrowContainer: Story = {
  render: () => (
    <div className="w-[280px] border border-dashed border-(--border-subtle) p-3">
      <BarList caption="Self-consumption" data={SELF_CONSUMPTION} max={100} valueFormatter={percent} />
    </div>
  ),
}

export const ClickableRows: Story = {
  render: () => (
    <div className="max-w-md">
      <BarList
        caption="Annual export to grid (MWh)"
        data={[
          { name: 'Rooftop PV — Eindhoven', value: 412, subtitle: 'NL' },
          { name: 'Carport PV — Gent', value: 268, subtitle: 'BE', highlighted: true },
          { name: 'Ground-mount PV — Uppsala', value: 190, subtitle: 'SE3' },
        ]}
        valueFormatter={(v) => `${v.toLocaleString('en-US')} MWh`}
        onItemClick={() => {}}
      />
    </div>
  ),
}

export const Rounded: Story = {
  render: () => (
    <div className="w-[28rem] p-4">
      <BarList
        variant="rounded"
        caption="Self-consumption per LEC member"
        description="Share of on-site PV used locally, 2025"
        data={SELF_CONSUMPTION}
        max={100}
        valueFormatter={percent}
      />
    </div>
  ),
}
