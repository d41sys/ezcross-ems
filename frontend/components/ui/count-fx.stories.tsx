import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import * as React from 'react'
import { CountFx } from './count-fx'
import { Text } from './text'

const meta: Meta<typeof CountFx> = {
  title: 'Effects/CountFx',
  component: CountFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof CountFx>

export const AnnualCostSavings: Story = {
  render: () => (
    <div className="p-6 max-w-sm rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
      <Text as="span" variant="eyebrow">Annual Savings</Text>
      <div className="flex items-baseline gap-1 mt-1 text-2xl font-bold text-(--accent-text) text-numeric">
        <Text as="span" mono tone="brand">€</Text>
        <CountFx value={14250} speed={1200} separator="," />
      </div>
      <Text as="p" variant="small" className="mt-1">Simulated annual energy bill reduction</Text>
    </div>
  ),
}

export const BatteryCapacityKwh: Story = {
  render: () => (
    <div className="p-6 max-w-sm rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
      <Text as="span" variant="eyebrow">Storage Energy Output</Text>
      <div className="flex items-baseline gap-1 mt-1 text-2xl font-bold text-(--text-default) text-numeric">
        <CountFx value={482.6} speed={1000} decimals={1} />
        <Text as="span" size="sm" weight="normal" tone="muted">kWh</Text>
      </div>
      <Text as="p" variant="small" className="mt-1">Discharged in morning peak window</Text>
    </div>
  ),
}
