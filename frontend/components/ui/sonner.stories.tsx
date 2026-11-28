import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { toast } from 'sonner'
import { Toaster } from './sonner'
import { Button } from './button'

const meta: Meta<typeof Toaster> = {
  title: 'Primitives/Feedback/Toast',
  component: Toaster,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Toaster>

export const AllStatuses: Story = {
  name: 'Toast Notifications (All Statuses)',
  render: () => (
    <div className="flex flex-col gap-4 p-6">
      <Toaster />
      <div className="text-sm text-(--text-soft)">
        Click each button below to preview Sonner notifications styled with DigiRES tint tokens:
      </div>
      <div className="flex flex-wrap gap-2.5">
        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            toast.success('Simulation Completed', {
              description: '8,760h hourly dispatch calculated. LCOE: 84.50 €/MWh.',
            })
          }
        >
          Trigger Success Toast
        </Button>

        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            toast.error('Inverter Overload Fault', {
              description: 'PV generation exceeded 250 kW transformer rating at 13:45.',
            })
          }
        >
          Trigger Error Toast
        </Button>

        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            toast.warning('Missing Irradiance Values', {
              description: 'Dataset contains 14 null values interpolated via seasonal baseline.',
            })
          }
        >
          Trigger Warning Toast
        </Button>

        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            toast.info('Market Prices Synchronized', {
              description: 'EPEX spot prices updated for day-ahead auction delivery.',
            })
          }
        >
          Trigger Info Toast
        </Button>

        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            toast.loading('Solving Dispatch Model', {
              description: 'MILP optimizer iterating branch-and-bound nodes…',
            })
          }
        >
          Trigger Loading Toast
        </Button>
      </div>
    </div>
  ),
}
