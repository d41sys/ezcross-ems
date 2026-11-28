import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { RadioGroup, RadioGroupItem } from './radio-group'
import { FieldLabel } from './input'

const meta: Meta<typeof RadioGroup> = {
  title: 'Primitives/Inputs/RadioGroup',
  component: RadioGroup,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof RadioGroup>

export const SolidVariant: Story = {
  render: () => {
    const [strategy, setStrategy] = useState('self-consumption')
    return (
      <div className="max-w-md p-4">
        <RadioGroup value={strategy} onValueChange={setStrategy} aria-label="Dispatch strategy">
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="self-consumption" id="sc" />
            <FieldLabel htmlFor="sc" className="cursor-pointer">
              Self-Consumption Maximization (PV Priority)
            </FieldLabel>
          </div>
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="peak-shaving" id="ps" />
            <FieldLabel htmlFor="ps" className="cursor-pointer">
              Grid Peak Shaving (Cap: 250 kW)
            </FieldLabel>
          </div>
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="spot-arbitrage" id="sa" />
            <FieldLabel htmlFor="sa" className="cursor-pointer">
              Day-Ahead Spot Arbitrage (EPEX NL)
            </FieldLabel>
          </div>
        </RadioGroup>
      </div>
    )
  },
}

export const OutlineVariant: Story = {
  render: () => {
    const [country, setCountry] = useState('nl')
    return (
      <div className="max-w-md p-4">
        <RadioGroup variant="outline" value={country} onValueChange={setCountry} aria-label="Market region">
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="nl" id="opt-nl" />
            <FieldLabel htmlFor="opt-nl" className="cursor-pointer">
              Netherlands (Tennet TSO)
            </FieldLabel>
          </div>
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="be" id="opt-be" />
            <FieldLabel htmlFor="opt-be" className="cursor-pointer">
              Belgium (Elia TSO)
            </FieldLabel>
          </div>
          <div className="flex items-center gap-2.5">
            <RadioGroupItem value="se" id="opt-se" />
            <FieldLabel htmlFor="opt-se" className="cursor-pointer">
              Sweden (Svenska Kraftnät - SE3)
            </FieldLabel>
          </div>
        </RadioGroup>
      </div>
    )
  },
}

export const Disabled: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <RadioGroup defaultValue="locked-sc" disabled aria-label="Locked dispatch strategy">
        <div className="flex items-center gap-2.5">
          <RadioGroupItem value="locked-sc" id="d1" />
          <FieldLabel htmlFor="d1" className="text-(--text-muted)">Locked: Strict Zero Grid Feed-in</FieldLabel>
        </div>
        <div className="flex items-center gap-2.5">
          <RadioGroupItem value="locked-arb" id="d2" />
          <FieldLabel htmlFor="d2" className="text-(--text-muted)">Locked: Merchant Arbitrage (Unavailable)</FieldLabel>
        </div>
      </RadioGroup>
    </div>
  ),
}
