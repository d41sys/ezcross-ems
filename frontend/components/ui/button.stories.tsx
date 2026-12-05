import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Zap, Play, BatteryCharging, Download, Trash2, SunMedium, Flame, RefreshCw } from '@/components/ui/solar-icons'
import { Button } from './button'
import { Text } from './text'

const meta: Meta<typeof Button> = {
  title: 'UI/Actions/Button',
  component: Button,
  parameters: {
    layout: 'centered',
  },
  argTypes: {
    variant: {
      control: 'select',
      options: ['default', 'secondary', 'outline', 'ghost', 'destructive', 'link'],
    },
    size: {
      control: 'select',
      options: ['sm', 'default', 'lg', 'icon', 'icon-sm'],
    },
    shape: {
      control: 'select',
      options: ['pill', 'rounded', 'square'],
    },
    loading: {
      control: 'boolean',
    },
    disabled: {
      control: 'boolean',
    },
  },
}

export default meta
type Story = StoryObj<typeof Button>

export const Primary: Story = {
  args: {
    variant: 'default',
    children: 'Run 24h Optimization',
  },
}

export const Secondary: Story = {
  args: {
    variant: 'secondary',
    children: 'Configure Heat Pump',
  },
}

export const Outline: Story = {
  args: {
    variant: 'outline',
    children: 'Export Dispatch Plan (€/MWh)',
  },
}

export const Ghost: Story = {
  args: {
    variant: 'ghost',
    children: 'View Inverter Telemetry',
  },
}

export const Destructive: Story = {
  args: {
    variant: 'destructive',
    children: 'Emergency Grid Trip',
  },
}

export const Loading: Story = {
  args: {
    variant: 'default',
    loading: true,
    children: 'Solving MILP Model…',
  },
}

export const Disabled: Story = {
  args: {
    variant: 'default',
    disabled: true,
    children: 'Battery Depleted (0 kWh)',
  },
}

export const AllVariantsAndSizes: Story = {
  render: () => {
    const variants = ['default', 'secondary', 'outline', 'ghost', 'destructive'] as const
    const sizes = ['sm', 'default', 'lg'] as const

    return (
      <div className="flex flex-col gap-6 p-4">
        {variants.map((variant) => (
          <div key={variant} className="flex flex-col gap-2">
            <Text variant="eyebrow">Variant: {variant}</Text>
            <div className="flex items-center gap-3">
              {sizes.map((size) => (
                <Button key={size} variant={variant} size={size}>
                  {variant === 'default' && <Zap className="size-4" />}
                  {variant === 'secondary' && <BatteryCharging className="size-4" />}
                  {variant === 'outline' && <Download className="size-4" />}
                  {variant === 'destructive' && <Trash2 className="size-4" />}
                  {size.toUpperCase()} Asset
                </Button>
              ))}
              <Button variant={variant} size="icon" aria-label="Quick Action">
                <SunMedium className="size-4" />
              </Button>
              <Button variant={variant} size="icon-sm" aria-label="Small Action">
                <Flame className="size-3.5" />
              </Button>
            </div>
          </div>
        ))}
      </div>
    )
  },
}

export const Shapes: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <div className="flex items-center gap-3">
        <Button shape="pill">Pill Shape (Default)</Button>
        <Button shape="rounded">Rounded Shape</Button>
        <Button shape="square">Square Shape</Button>
      </div>
      <div className="flex items-center gap-3">
        <Button variant="secondary" shape="pill" size="sm">Pill 50 kWh</Button>
        <Button variant="secondary" shape="rounded" size="sm">Rounded 50 kWh</Button>
        <Button variant="secondary" shape="square" size="sm">Square 50 kWh</Button>
      </div>
    </div>
  ),
}

export const LoadingStates: Story = {
  render: () => (
    <div className="flex flex-wrap items-center gap-3 p-4">
      <Button loading>Simulating PV Array</Button>
      <Button variant="secondary" loading>Fetching Day-Ahead Prices</Button>
      <Button variant="outline" loading>Connecting Meter</Button>
      <Button variant="destructive" loading>Halting Turbines</Button>
      <Button size="icon" loading aria-label="Syncing">
        <RefreshCw className="size-4" />
      </Button>
    </div>
  ),
}

export const WithIcons: Story = {
  render: () => (
    <div className="flex flex-wrap items-center gap-3 p-4">
      <Button>
        <Play className="size-4" />
        Start Simulation
      </Button>
      <Button variant="secondary">
        <BatteryCharging className="size-4" />
        Charge 250 kWh
      </Button>
      <Button variant="outline">
        <Download className="size-4" />
        Export CSV
      </Button>
      <Button size="icon" aria-label="Solar Farm">
        <SunMedium className="size-4" />
      </Button>
    </div>
  ),
}
