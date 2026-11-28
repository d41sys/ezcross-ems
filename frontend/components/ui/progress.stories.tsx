import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Progress } from './progress'

const meta: Meta<typeof Progress> = {
  title: 'Primitives/Feedback/Progress',
  component: Progress,
  tags: ['autodocs'],
  argTypes: {
    variant: {
      control: 'select',
      options: ['default', 'brand', 'success', 'warning', 'danger', 'info', 'segmented'],
    },
    size: {
      control: 'select',
      options: ['sm', 'md', 'lg'],
    },
    value: {
      control: { type: 'range', min: 0, max: 100, step: 1 },
    },
  },
}

export default meta
type Story = StoryObj<typeof Progress>

export const Default: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <Progress value={68} label="District self-consumption rate" />
    </div>
  ),
}

export const Segmented: Story = {
  name: 'Segmented (BU Cloud Tier style)',
  render: () => (
    <div className="flex max-w-md flex-col gap-6 p-4">
      <Progress
        variant="segmented"
        segments={5}
        value={60}
        label="Microgrid Dispatch Tier (3 / 5 Active)"
      />
      <Progress
        variant="segmented"
        segments={4}
        value={100}
        label="Battery Pack SOH (4 / 4 Healthy)"
      />
      <Progress
        variant="segmented"
        segments={6}
        value={33}
        label="Renewable Curtailment Level (2 / 6)"
      />
    </div>
  ),
}

export const StatusVariants: Story = {
  name: 'Status Variants',
  render: () => (
    <div className="flex max-w-md flex-col gap-5 p-4">
      <Progress value={85} variant="brand" label="Rooftop PV capacity factor" />
      <Progress value={92} variant="success" label="Thermal storage charge level" />
      <Progress value={45} variant="info" label="Telemetry pipeline ingestion" />
      <Progress value={78} variant="warning" label="Substation transformer load" />
      <Progress value={96} variant="danger" label="Peak line thermal limit (Near overload)" />
    </div>
  ),
}

export const Sizes: Story = {
  name: 'Sizes (sm h-1.5, md h-2, lg h-2.5)',
  render: () => (
    <div className="flex max-w-md flex-col gap-5 p-4">
      <Progress value={50} size="sm" label="Compact (sm: h-1.5)" />
      <Progress value={50} size="md" label="Default (md: h-2)" />
      <Progress value={50} size="lg" label="Spacious (lg: h-2.5)" />
    </div>
  ),
}

export const Indeterminate: Story = {
  name: 'Indeterminate Loading State',
  render: () => (
    <div className="max-w-md p-4">
      <Progress indeterminate label="Calibrating heat network hydraulics…" />
    </div>
  ),
}
