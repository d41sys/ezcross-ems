import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { TickRuler } from './tick-ruler'

const meta: Meta<typeof TickRuler> = {
  title: 'Charts/TickRuler',
  component: TickRuler,
  parameters: { layout: 'padded' },
}

export default meta
type Story = StoryObj<typeof TickRuler>

export const DayAheadPriceRange: Story = {
  render: () => (
    <div className="max-w-xl">
      <TickRuler
        caption="Day-ahead price range · EPEX NL"
        description="Today's hourly min–max, current hour marked"
        valueLabel="€ 87.40 /MWh"
        range={[-20, 180]}
        ticks={41}
        majorInterval={5}
        highlightRange={[12, 142]}
        markers={[{ value: 87.4, label: 'Now € 87.40' }]}
        tickFormatter={(v) => `€${Math.round(v)}`}
      />
    </div>
  ),
}

export const MultipleMarkers: Story = {
  render: () => (
    <div className="max-w-xl">
      <TickRuler
        caption="Imbalance price vs. dispatch thresholds (€/MWh)"
        range={[0, 300]}
        ticks={61}
        majorInterval={10}
        markers={[
          { value: 65, label: 'Charge ≤ 65', tone: 'neutral' },
          { value: 212, label: 'Discharge ≥ 212', tone: 'neutral' },
          { value: 148, label: 'Now 148' },
        ]}
      />
    </div>
  ),
}

export const NarrowContainer: Story = {
  render: () => (
    <div className="w-[280px] border border-dashed border-(--border-subtle) p-3">
      <TickRuler
        caption="Price range SE3"
        range={[-20, 180]}
        highlightRange={[12, 142]}
        currentValue={87.4}
        tickFormatter={(v) => `${Math.round(v)}`}
      />
    </div>
  ),
}
