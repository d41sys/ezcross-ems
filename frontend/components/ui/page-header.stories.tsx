import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Plus, Download, Database, BarChart2, Shield } from '@/components/ui/solar-icons'
import { Badge } from './badge'
import { Button } from './button'
import { PageHeader } from './page-header'
import { Skeleton } from './skeleton'

const meta: Meta<typeof PageHeader> = {
  title: 'Components/PageHeader',
  component: PageHeader,
  tags: ['autodocs'],
  argTypes: {
    size: { control: 'inline-radio', options: ['sm', 'md', 'lg'] },
    titleAs: { control: 'inline-radio', options: ['h1', 'h2'] },
    loading: { control: 'boolean' },
  },
  decorators: [
    (Story) => (
      <div className="max-w-5xl">
        <Story />
      </div>
    ),
  ],
}

export default meta
type Story = StoryObj<typeof PageHeader>

export const Default: Story = {
  args: {
    eyebrow: 'Time-Series Data',
    title: 'Datasets',
    description: 'Browse, upload, and manage 15-minute resolution power flow and meteorological profiles.',
    icon: <Database />,
    actions: (
      <>
        <Button variant="outline" size="sm">Export Manifest</Button>
        <Button size="sm">
          <Plus className="size-4" />
          Upload Dataset
        </Button>
      </>
    ),
  },
}

export const WithStats: Story = {
  args: {
    eyebrow: 'Analytics · Amsterdam Pilot',
    title: 'Model Comparison',
    description: 'Benchmarking ensemble and deep learning architectures against measured district profiles.',
    icon: <BarChart2 />,
    stats: [
      { label: 'Best MAE', value: '4.12', unit: 'kW', delta: -12.4, tone: 'success' },
      { label: 'Best MAPE', value: '6.84%', trend: 'LightGBM' },
      { label: 'Coverage P10–P90', value: '92.4%', delta: 2.1, tone: 'brand' },
      { label: 'Trained models', value: '8', unit: 'active' },
    ],
    actions: (
      <Button variant="outline" size="sm">
        <Download className="size-4" />
        Export CSV
      </Button>
    ),
  },
}

export const Regulatory: Story = {
  args: {
    eyebrow: 'EU AI Act · Regulation 2024/1689',
    title: 'Compliance & Governance',
    description: 'Transparency and risk management oversight for automated flexibility dispatch algorithms.',
    icon: <Shield />,
    badge: <Badge variant="success">Compliant</Badge>,
    children: (
      <>
        <Badge variant="neutral">Article 9 Risk Management</Badge>
        <Badge variant="neutral">Article 13 Transparency</Badge>
        <Badge variant="neutral">Article 14 Human Oversight</Badge>
      </>
    ),
  },
}

/** Detail/sub page contract: one compact row "‹ back | title", description on the next line. */
export const DetailPage: Story = {
  args: {
    title: 'New forecast',
    description: 'Pick a dataset, a target column and a horizon, then run now or on a schedule.',
    back: { href: '/forecasting', label: 'Forecasting' },
    actions: (
      <Button size="sm">
        <Plus aria-hidden="true" />
        Create forecast
      </Button>
    ),
  },
}

export const DetailPageWithBadge: Story = {
  args: {
    title: 'Run #1041',
    back: { href: '/optimization', label: 'Optimization' },
    badge: <Badge status="completed" />,
  },
}

export const Loading: Story = {
  args: {
    eyebrow: 'Time-Series Data',
    icon: <Database />,
    loading: true,
    actions: <Skeleton className="h-8 w-32 rounded-full" />,
  },
}
