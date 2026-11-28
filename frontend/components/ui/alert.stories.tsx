import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Alert, AlertDescription, AlertTitle } from './alert'
import { Button } from './button'

const meta: Meta<typeof Alert> = {
  title: 'Primitives/Feedback/Alert',
  component: Alert,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Alert>

export const AllVariants: Story = {
  name: 'All Alert Variants',
  render: () => (
    <div className="flex flex-col gap-4 p-6">
      <Alert
        variant="neutral"
        title="Scheduled Maintenance Notice"
        description="Weather station telemetry offline tomorrow 02:00–04:00 UTC for sensor recalibration."
      />

      <Alert
        variant="info"
        title="Day-ahead Spot Optimization Active"
        description="Hourly battery charge cycles are scheduled against EPEX day-ahead auction clearing prices (NL €68.40/MWh)."
      />

      <Alert
        variant="success"
        title="100% Renewable Self-Sufficiency Reached"
        description="Community microgrid ran entirely on rooftop solar PV (145 kWp) and BESS (500 kWh) between 11:00 and 16:30."
      />

      <Alert
        variant="warning"
        title="Transformer Headroom Constrained"
        description="Substation feeder operating at 91.4% capacity (1.14 MVA of 1.25 MVA contract capacity)."
      />

      <Alert
        variant="danger"
        title="Reverse Power Flow Exceeded Safe Threshold"
        description="Export back to distribution grid reached 480 kW, tripping reverse-power relay protection."
      />
    </div>
  ),
}

export const Compact: Story = {
  name: 'Compact Size (sm/compact)',
  render: () => (
    <div className="flex flex-col gap-3 p-6 max-w-lg">
      <Alert
        size="compact"
        variant="warning"
        title="Negative Pricing Window"
        description="Day-ahead prices drop to -18.50 €/MWh between 13:00 and 15:00."
      />
      <Alert
        size="compact"
        variant="danger"
        description="Model convergence failed after 1,000 iterations. Check asset constraints."
      />
    </div>
  ),
}

export const DismissibleAndAction: Story = {
  name: 'Dismissible with Action Slot',
  render: () => (
    <div className="p-6 max-w-xl">
      <Alert
        variant="info"
        title="New Tariff Structure Available"
        description="SE4 dynamic tariffs updated with latest network transmission tariffs."
        dismissible
        action={
          <Button variant="ghost" size="sm">
            Review
          </Button>
        }
      />
    </div>
  ),
}
