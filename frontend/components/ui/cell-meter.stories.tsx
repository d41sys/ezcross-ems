import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { CellMeter } from './cell-meter'

const meta: Meta<typeof CellMeter> = {
  title: 'Charts/CellMeter',
  component: CellMeter,
  parameters: { layout: 'padded' },
}

export default meta
type Story = StoryObj<typeof CellMeter>

export const BessStateOfCharge: Story = {
  render: () => (
    <div className="max-w-sm">
      <CellMeter
        caption="BESS state of charge"
        description="500 kWh · Eindhoven North"
        value={68}
        valueLabel="68 % · 340 kWh"
        totalCells={20}
        minLabel="0 %"
        midLabel="50 %"
        maxLabel="100 %"
      />
    </div>
  ),
}

export const Tones: Story = {
  render: () => (
    <div className="flex max-w-sm flex-col gap-5">
      <CellMeter caption="BESS NL-01" value={82} valueLabel="82 %" />
      <CellMeter caption="BESS BE-02 (low SoC)" value={24} valueLabel="24 %" tone="warning" />
      <CellMeter caption="BESS SE-03 (reserve floor)" value={8} valueLabel="8 %" tone="danger" />
    </div>
  ),
}

export const SmallInNarrowCard: Story = {
  render: () => (
    <div className="w-[280px] border border-dashed border-(--border-subtle) p-3">
      <CellMeter size="sm" caption="Self-sufficiency" value={37.1} valueLabel="37.1 %" totalCells={12} />
    </div>
  ),
}
