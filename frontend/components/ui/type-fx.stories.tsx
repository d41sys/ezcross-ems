import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { TypeFx } from './type-fx'
import { Text } from './text'

const meta: Meta<typeof TypeFx> = {
  title: 'Effects/TypeFx',
  component: TypeFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof TypeFx>

export const SolverStatusCycle: Story = {
  render: () => (
    <div className="p-8 max-w-md">
      <div className="p-6 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
        <Text as="span" variant="eyebrow" className="block mb-2">Live Optimizer Process</Text>
        <div className="font-mono text-base font-semibold text-(--accent-text) min-h-[1.5rem]">
          <TypeFx
            words={[
              'Ingesting hourly load curves...',
              'Calculating heat pump thermal bounds...',
              'Optimizing battery state of charge...',
              'Clearing day-ahead market arbitrage...',
              'Optimal district schedule converged.',
            ]}
            speed={60}
            hold={1500}
            loop
          />
        </div>
      </div>
    </div>
  ),
}
