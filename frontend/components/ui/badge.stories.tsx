import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import * as React from 'react'
import {
  Activity,
  Battery,
  Flame,
  Globe2,
  PlugZap,
  Sun,
  Zap,
} from '@/components/ui/solar-icons'
import {
  Badge,
  BadgeGroup,
  type BadgeVariant,
  type BadgeSize,
} from './badge'
import { Text } from './text'

const meta: Meta<typeof Badge> = {
  title: 'Primitives/Display/Badge',
  component: Badge,
  tags: ['autodocs'],
  argTypes: {
    variant: {
      control: 'select',
      options: [
        'neutral',
        'outline',
        'brand',
        'success',
        'warning',
        'danger',
        'info',
        'solid',
        'electric_demand',
        'pv_generation',
        'market_price',
        'heat_demand',
      ],
    },
    shape: {
      control: 'radio',
      options: ['pill', 'rounded'],
    },
    size: {
      control: 'radio',
      options: ['xs', 'sm', 'md', 'lg'],
    },
    dot: { control: 'boolean' },
    mono: { control: 'boolean' },
    disabled: { control: 'boolean' },
  },
}

export default meta
type Story = StoryObj<typeof Badge>

export const Default: Story = {
  args: {
    children: 'Baseline Grid',
    variant: 'neutral',
    shape: 'pill',
    size: 'md',
  },
}

export const AllVariants: Story = {
  render: () => {
    const variants: { variant: BadgeVariant; label: string }[] = [
      { variant: 'neutral', label: 'Neutral · Baseline' },
      { variant: 'outline', label: 'Outline · Draft' },
      { variant: 'brand', label: 'Brand · DigiRES Optimised' },
      { variant: 'success', label: 'Success · Grid Connected' },
      { variant: 'warning', label: 'Warning · Peak Tariff' },
      { variant: 'danger', label: 'Danger · Curtailment' },
      { variant: 'info', label: 'Info · Forecast Queued' },
      { variant: 'solid', label: 'Solid · 48 Active' },
      { variant: 'electric_demand', label: 'Electric Demand · 128.4 kW' },
      { variant: 'pv_generation', label: 'PV Generation · 45.2 kWp' },
      { variant: 'market_price', label: 'Market Price · €84.50/MWh' },
      { variant: 'heat_demand', label: 'Heat Demand · 62.0 kWth' },
    ]

    return (
      <div className="flex flex-col gap-4 p-4">
        <Text as="span" variant="eyebrow">All Semantic & Domain Variants</Text>
        <div className="flex flex-wrap gap-2.5">
          {variants.map((v) => (
            <Badge key={v.variant} variant={v.variant}>
              {v.label}
            </Badge>
          ))}
        </div>
      </div>
    )
  },
}

export const Shapes: Story = {
  render: () => (
    <div className="flex flex-col gap-6 p-4">
      <div className="flex flex-col gap-2">
        <Text as="span" variant="eyebrow">Pill Shape (rounded-full)</Text>
        <div className="flex flex-wrap gap-2">
          <Badge shape="pill" variant="neutral">Neutral Pill</Badge>
          <Badge shape="pill" variant="brand">Brand Pill</Badge>
          <Badge shape="pill" variant="success">Success Pill</Badge>
          <Badge shape="pill" variant="warning">Warning Pill</Badge>
          <Badge shape="pill" variant="danger">Danger Pill</Badge>
          <Badge shape="pill" variant="info">Info Pill</Badge>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <Text as="span" variant="eyebrow">Rounded Shape (rounded-xs / 6px)</Text>
        <div className="flex flex-wrap gap-2">
          <Badge shape="rounded" variant="neutral">Neutral Tag</Badge>
          <Badge shape="rounded" variant="brand">Brand Tag</Badge>
          <Badge shape="rounded" variant="success">Success Tag</Badge>
          <Badge shape="rounded" variant="warning">Warning Tag</Badge>
          <Badge shape="rounded" variant="danger">Danger Tag</Badge>
          <Badge shape="rounded" variant="info">Info Tag</Badge>
        </div>
      </div>
    </div>
  ),
}

export const Sizes: Story = {
  render: () => {
    const sizes: BadgeSize[] = ['xs', 'sm', 'md', 'lg']
    return (
      <div className="flex items-center gap-3 p-4">
        {sizes.map((s) => (
          <Badge key={s} size={s} variant="brand">
            Size {s.toUpperCase()}
          </Badge>
        ))}
      </div>
    )
  },
}

export const WithDot: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">Status Dots</Text>
      <div className="flex flex-wrap gap-2.5">
        <Badge dot variant="neutral">Idle · 0 kW</Badge>
        <Badge dot variant="brand">Optimising</Badge>
        <Badge dot variant="success">Live · 240 kW Connected</Badge>
        <Badge dot variant="warning">Peak Shaving Active</Badge>
        <Badge dot variant="danger">Frequency Fault (49.8 Hz)</Badge>
        <Badge dot variant="info">DA Scheduled</Badge>
        <Badge dot variant="electric_demand">Load Profile</Badge>
        <Badge dot variant="pv_generation">Rooftop Solar</Badge>
        <Badge dot variant="market_price">EPEX Spot NL</Badge>
        <Badge dot variant="heat_demand">District Heating</Badge>
      </div>
    </div>
  ),
}

export const WithIcons: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">With Asset Icons</Text>
      <div className="flex flex-wrap gap-2.5">
        <Badge variant="warning" icon={Sun}>
          120 kWp Solar PV
        </Badge>
        <Badge variant="info" icon={Battery}>
          500 kWh BESS
        </Badge>
        <Badge variant="neutral" icon={Flame}>
          85 kW Heat Pump
        </Badge>
        <Badge variant="success" icon={PlugZap}>
          EV Charging Station
        </Badge>
        <Badge variant="brand" icon={Zap}>
          Bi-level Energy Arbitrage
        </Badge>
        <Badge variant="market_price" icon={Globe2}>
          Nord Pool SE3
        </Badge>
        <Badge variant="electric_demand" icon={Activity}>
          Peak: 310 kW
        </Badge>
      </div>
    </div>
  ),
}

export const MonoEyebrow: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">Browser Use-style Meta Chips (mono)</Text>
      <div className="flex flex-wrap gap-2">
        <Badge mono variant="neutral" shape="rounded">TIER 0</Badge>
        <Badge mono variant="brand" shape="rounded">EXP-402</Badge>
        <Badge mono variant="info" shape="rounded">MODEL V3</Badge>
        <Badge mono variant="success" shape="rounded">PAR 0.98</Badge>
        <Badge mono variant="warning" shape="rounded">SOC 18%</Badge>
        <Badge mono variant="danger" shape="rounded">ERR 503</Badge>
      </div>
    </div>
  ),
}

export const RemovableFilters: Story = {
  render: () => {
    function FilterDemo() {
      const [filters, setFilters] = React.useState([
        'Solar Rooftop',
        'BESS 500 kWh',
        'Heat Pump',
        'Dynamic Tariffs',
      ])

      const removeFilter = (item: string) => {
        setFilters((prev) => prev.filter((f) => f !== item))
      }

      return (
        <div className="flex flex-col gap-3 p-4">
          <Text as="span" variant="eyebrow">Dismissible / Removable Filter Chips</Text>
          <BadgeGroup>
            {filters.map((f) => (
              <Badge
                key={f}
                variant="brand"
                onRemove={() => removeFilter(f)}
              >
                {f}
              </Badge>
            ))}
          </BadgeGroup>
          {filters.length === 0 && (
            <Text as="span" variant="small" tone="muted">All filters cleared.</Text>
          )}
        </div>
      )
    }

    return <FilterDemo />
  },
}

export const StatusMapping: Story = {
  render: () => {
    const rawStatuses = [
      'completed',
      'running',
      'queued',
      'pending',
      'failed',
      'error',
      'fresh',
      'stale',
      'not_run',
      'scheduled',
      'optimal',
      'draft',
      'inactive',
    ]

    return (
      <div className="flex flex-col gap-4 p-4">
        <Text as="span" variant="eyebrow">Lifecycle status (`status` prop)</Text>
        <div className="flex flex-wrap gap-2">
          {(['draft', 'published', 'queued', 'pending', 'running', 'completed', 'paused', 'warning', 'failed', 'cancelled'] as const).map((s) => (
            <Badge key={s} status={s} />
          ))}
        </div>
        <Text as="span" variant="eyebrow">API spellings and other states</Text>
        <div className="flex flex-wrap gap-2">
          {rawStatuses.map((s) => (
            <Badge key={s} status={s} size="sm" />
          ))}
        </div>
      </div>
    )
  },
}

export const DisabledAndDismissible: Story = {
  render: () => (
    <div className="flex flex-col gap-6 p-4">
      <div className="flex flex-col gap-2">
        <Text as="span" variant="eyebrow">Dismissible (onRemove)</Text>
        <div className="flex flex-wrap gap-2">
          <Badge variant="neutral" onRemove={() => {}}>Dismissible</Badge>
          <Badge variant="brand" onRemove={() => {}}>PV Array</Badge>
          <Badge variant="success" onRemove={() => {}}>Connected</Badge>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <Text as="span" variant="eyebrow">Disabled State</Text>
        <div className="flex flex-wrap gap-2">
          <Badge disabled variant="neutral">Disabled Neutral</Badge>
          <Badge disabled variant="brand">Disabled Brand</Badge>
          <Badge disabled variant="success">Disabled Success</Badge>
        </div>
      </div>
    </div>
  ),
}
