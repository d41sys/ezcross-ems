import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Checkbox } from './checkbox'
import { FieldLabel } from './input'

const meta: Meta<typeof Checkbox> = {
  title: 'Primitives/Inputs/Checkbox',
  component: Checkbox,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Checkbox>

export const Default: Story = {
  args: {
    'aria-label': 'Select asset',
  },
}

export const DotIndicator: Story = {
  render: () => (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2.5">
        <Checkbox id="dot-1" indicator="dot" defaultChecked />
        <FieldLabel htmlFor="dot-1" className="cursor-pointer">
          Dot indicator (checked)
        </FieldLabel>
      </div>
      <div className="flex items-center gap-2.5">
        <Checkbox id="dot-2" indicator="dot" />
        <FieldLabel htmlFor="dot-2" className="cursor-pointer">
          Dot indicator (unchecked)
        </FieldLabel>
      </div>
    </div>
  ),
}

export const WithLabel: Story = {
  render: () => (
    <div className="flex items-center gap-2.5 max-w-md">
      <Checkbox id="curtail-pv" defaultChecked />
      <FieldLabel htmlFor="curtail-pv" className="cursor-pointer select-none">
        Curtail Solar PV output during negative price intervals (&lt; 0 €/MWh)
      </FieldLabel>
    </div>
  ),
}

export const AllStates: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4 w-96">
      <div className="flex items-center gap-2.5">
        <Checkbox id="c1" />
        <FieldLabel htmlFor="c1" className="cursor-pointer">Unchecked (Include EV Charging)</FieldLabel>
      </div>
      <div className="flex items-center gap-2.5">
        <Checkbox id="c2" defaultChecked />
        <FieldLabel htmlFor="c2" className="cursor-pointer">Checked (Include 200 kWh BESS Storage)</FieldLabel>
      </div>
      <div className="flex items-center gap-2.5">
        <Checkbox id="c3" checked="indeterminate" />
        <FieldLabel htmlFor="c3" className="cursor-pointer">Indeterminate (Mixed Substation Assets)</FieldLabel>
      </div>
      <div className="flex items-center gap-2.5">
        <Checkbox id="c4" indicator="dot" defaultChecked />
        <FieldLabel htmlFor="c4" className="cursor-pointer">Dot style (Active Grid Interconnection)</FieldLabel>
      </div>
      <div className="flex items-center gap-2.5 opacity-60">
        <Checkbox id="c5" disabled />
        <FieldLabel htmlFor="c5">Disabled Unchecked (District Heating Offline)</FieldLabel>
      </div>
      <div className="flex items-center gap-2.5 opacity-60">
        <Checkbox id="c6" disabled defaultChecked />
        <FieldLabel htmlFor="c6">Disabled Checked (Safety Feeder Interlock Active)</FieldLabel>
      </div>
    </div>
  ),
}
