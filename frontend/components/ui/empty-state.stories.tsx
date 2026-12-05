import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { fn } from 'storybook/test'
import { CalendarClock, Database, FlaskConical, Plus, Upload } from '@/components/ui/solar-icons'
import { Button } from './button'
import { EmptyState } from './empty-state'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './table'

const meta: Meta<typeof EmptyState> = {
  title: 'Components/EmptyState',
  component: EmptyState,
  tags: ['autodocs'],
  argTypes: {
    size: { control: 'inline-radio', options: ['default', 'compact'] },
    variant: { control: 'inline-radio', options: ['plain', 'dashed'] },
  },
  decorators: [
    (Story) => (
      <div className="max-w-2xl">
        <Story />
      </div>
    ),
  ],
}

export default meta
type Story = StoryObj<typeof EmptyState>

export const Default: Story = {
  args: {
    icon: <FlaskConical />,
    title: 'No experiments yet',
    description: 'Run a forecasting or optimisation workflow and its results will appear here.',
    action: (
      <Button size="sm">
        <Plus aria-hidden="true" />
        New experiment
      </Button>
    ),
    secondaryAction: (
      <Button size="sm" variant="outline">
        Browse templates
      </Button>
    ),
  },
}

export const Dashed: Story = {
  args: {
    variant: 'dashed',
    icon: <Upload />,
    title: 'Drop a CSV to add a dataset',
    description: '15-minute or hourly time series, up to 50 MB.',
    action: (
      <Button size="sm" variant="outline">
        Choose file
      </Button>
    ),
  },
}

export const FilteredEmpty: Story = {
  args: {
    icon: <Database />,
    title: 'No matching datasets',
    description: 'Change the filter or search to see more datasets.',
    onReset: fn(),
  },
}

export const Compact: Story = {
  args: {
    size: 'compact',
    icon: <CalendarClock />,
    title: 'No scheduled runs',
    description: 'Scheduled experiments show up here.',
  },
}

export const InTable: Story = {
  render: () => (
    <div className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg)">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Asset</TableHead>
            <TableHead numeric>Capacity (kWh)</TableHead>
            <TableHead>Status</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell colSpan={3} className="p-0">
              <EmptyState
                size="compact"
                icon={<Database />}
                title="No energy assets found"
                description="Connect telemetry nodes or add a simulated asset."
              />
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  ),
}
