import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Database, FileDown, Play, Upload, UserPlus } from 'lucide-react'
import { Badge } from './badge'
import { Timeline, type TimelineItem } from './timeline'

const meta: Meta<typeof Timeline> = {
  title: 'Components/Timeline',
  component: Timeline,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Timeline>

const simulationTimeline: TimelineItem[] = [
  {
    label: 'Weather & Price Feed Ingestion',
    description: 'Downloaded 8760 hourly records from ENTSO-E SE3 and PVGIS.',
    state: 'success',
  },
  {
    label: 'Thermal Network Hydraulic Solve',
    description: 'Converged mass flow rates and district pipeline friction losses.',
    state: 'success',
  },
  {
    label: 'Mixed-Integer Dispatch Optimization',
    description: 'Solving BESS state-of-charge trajectory across 168h rolling horizon.',
    state: 'active',
  },
  {
    label: 'Sensitivity & Monte Carlo Risk Analysis',
    description: 'Assesses fuel price volatility and wind curtailment probabilities.',
    state: 'default',
  },
]

export const Vertical: Story = {
  name: 'Vertical Simulation Timeline',
  render: () => (
    <div className="max-w-md p-4">
      <Timeline items={simulationTimeline} direction="vertical" />
    </div>
  ),
}

export const Horizontal: Story = {
  name: 'Horizontal Process Steps',
  render: () => (
    <div className="max-w-3xl p-4">
      <Timeline items={simulationTimeline} direction="horizontal" />
    </div>
  ),
}

export const WithErrorState: Story = {
  name: 'With Error State',
  render: () => (
    <div className="max-w-md p-4">
      <Timeline
        items={[
          {
            label: 'Data Validation',
            description: 'Time-series continuity verified.',
            state: 'success',
          },
          {
            label: 'Power Flow Constraint Check',
            description: 'Substation transformer overload limit (1.2 MVA) exceeded.',
            state: 'error',
          },
          {
            label: 'Final Report Generation',
            description: 'Awaiting constraint resolution.',
            state: 'default',
          },
        ]}
      />
    </div>
  ),
}

const withTimes: TimelineItem[] = simulationTimeline.map((item, i) => ({ ...item, time: ['08:20:06', '08:20:41', '08:21:10', '—'][i] }))

export const Numbered: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <Timeline variant="numbered" items={withTimes} />
    </div>
  ),
}

export const ActivityFeed: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <Timeline
        variant="icon"
        items={[
          { label: 'Anna de Vries uploaded a dataset', description: 'amsterdam-noord-load-2026.csv', time: '2 min ago', icon: <Upload />, state: 'success' },
          { label: 'Dispatch run started', description: 'MILP · HiGHS · July 2026', time: '14 min ago', icon: <Play />, state: 'active' },
          { label: 'Erik Lindqvist joined the workspace', time: '1 h ago', icon: <UserPlus /> },
          { label: 'Tariff table refreshed', description: 'EPEX NL day-ahead, 744 hours', time: 'Yesterday', icon: <Database /> },
          { label: 'Report exported', time: '2 d ago', icon: <FileDown />, content: <Badge size="sm" mono>PDF · 1.2 MB</Badge> },
        ]}
      />
    </div>
  ),
}

export const CompactLog: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <Timeline
        variant="compact"
        items={[
          { label: 'forecast_load completed', time: '08:20:41', state: 'success' },
          { label: 'forecast_pv retrying (attempt 2)', time: '08:20:52', state: 'warning' },
          { label: 'optimize_rule_based running', time: '08:21:03', state: 'active' },
          { label: 'optimize_milp failed: solver timeout', time: '08:25:44', state: 'error' },
          { label: 'report pending', time: '—' },
        ]}
      />
    </div>
  ),
}

export const Cards: Story = {
  render: () => (
    <div className="max-w-lg p-4">
      <Timeline variant="card" items={withTimes} />
    </div>
  ),
}
