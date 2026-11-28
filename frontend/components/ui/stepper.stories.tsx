import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Stepper } from './stepper'

const meta: Meta<typeof Stepper> = {
  title: 'Components/Stepper',
  component: Stepper,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Stepper>

const wizardSteps = [
  { id: 'assets', label: 'Asset Sizing', description: 'Define PV & BESS capacities' },
  { id: 'tariffs', label: 'Market Tariffs', description: 'Select dynamic price curves' },
  { id: 'dispatch', label: 'Dispatch Model', description: 'Configure optimization solver' },
  { id: 'results', label: 'Scenario Results', description: 'Review KPI and cash flow charts' },
]

export const LinearHorizontal: Story = {
  name: 'Linear Horizontal',
  render: () => (
    <div className="max-w-3xl p-6">
      <Stepper
        currentStep={2}
        steps={wizardSteps}
      />
    </div>
  ),
}

export const PhaseGrouped: Story = {
  name: 'Phase Grouped (Wizard)',
  render: () => (
    <div className="max-w-3xl rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-2">
      <Stepper
        currentStep={3}
        steps={[
          { id: 'p1-s1', label: 'District Geo' },
          { id: 'p1-s2', label: 'Load Profile' },
          { id: 'p2-s1', label: 'Battery Chemistry' },
          { id: 'p2-s2', label: 'Solar Azimuth' },
          { id: 'p3-s1', label: 'Simulation Run' },
        ]}
        phases={[
          { label: 'ENVIRONMENT', stepIds: ['p1-s1', 'p1-s2'] },
          { label: 'ASSETS', stepIds: ['p2-s1', 'p2-s2'] },
          { label: 'SOLVE', stepIds: ['p3-s1'] },
        ]}
      />
    </div>
  ),
}

export const CompletedSteps: Story = {
  name: 'Completed Steps',
  render: () => (
    <div className="max-w-3xl p-6">
      <Stepper
        currentStep={4}
        steps={wizardSteps}
      />
    </div>
  ),
}
