import * as React from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Sun, BatteryCharging, Zap, Thermometer, ArrowUpRight } from 'lucide-react'
import { Badge } from './badge'
import { Button } from './button'
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardEyebrow,
  CardAction,
  CardContent,
  CardFooter,
  CardStat,
} from './card'
import { Text } from './text'

const meta: Meta<typeof Card> = {
  title: 'Primitives/Display/Card',
  component: Card,
  tags: ['autodocs'],
  argTypes: {
    surface: {
      control: 'select',
      options: ['default', 'subtle'],
    },
    shadow: {
      control: 'boolean',
    },
    interactive: {
      control: 'boolean',
    },
    selectable: {
      control: 'boolean',
    },
    selected: {
      control: 'boolean',
    },
  },
}

export default meta
type Story = StoryObj<typeof Card>

export const Default: Story = {
  render: () => (
    <div className="max-w-md p-4">
      <Card>
        <CardHeader>
          <CardEyebrow>Asset Profile · NL-AMS-01</CardEyebrow>
          <CardTitle>Rooftop Solar PV Array</CardTitle>
          <CardDescription>250 kWp bifacial monocrystalline system on Amsterdam Science Park.</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-between text-sm">
            <Text as="span" className="text-(--text-muted)">Current generation</Text>
            <Text as="span" mono className="text-numeric font-medium text-(--text-default)">184.2 kW</Text>
          </div>
        </CardContent>
        <CardFooter className="flex justify-between border-t border-(--border-subtle) pt-4">
          <Text as="span" className="text-xs text-(--text-muted)">Grid zone: TenneT NL</Text>
          <Badge variant="success">Operational</Badge>
        </CardFooter>
      </Card>
    </div>
  ),
}

export const Interactive: Story = {
  name: 'Interactive (Hover Animation)',
  render: () => (
    <div className="grid max-w-2xl grid-cols-1 gap-4 p-4 sm:grid-cols-2">
      <Card interactive arrow="up-right" className="p-5">
        <CardEyebrow>Market Dispatch</CardEyebrow>
        <CardTitle className="mt-1">Day-Ahead Auction</CardTitle>
        <CardDescription className="mt-1.5">
          EPEX SPOT clearing results for SE3 Stockholm bidding area at €68.40/MWh.
        </CardDescription>
      </Card>
      <Card interactive arrow="right" className="p-5">
        <CardEyebrow>Flexibility Trading</CardEyebrow>
        <CardTitle className="mt-1">FCR-N Capacity Bid</CardTitle>
        <CardDescription className="mt-1.5">
          Svenska kraftnät frequency containment reservation: 1.2 MW committed.
        </CardDescription>
      </Card>
    </div>
  ),
}

export const Selectable: Story = {
  name: 'Selectable (Wizard / Options)',
  render: () => {
    const [selected, setSelected] = React.useState('nl')

    const options = [
      {
        id: 'nl',
        title: 'Netherlands (TenneT)',
        tariff: '€84.20/MWh',
        desc: 'GOPACS intraday congestion management + aFRR balancing.',
      },
      {
        id: 'se',
        title: 'Sweden (Svenska kraftnät)',
        tariff: '€42.10/MWh',
        desc: 'SE3 bidding zone with hydro buffer and FCR-D reserves.',
      },
      {
        id: 'be',
        title: 'Belgium (Elia)',
        tariff: '€91.50/MWh',
        desc: 'mFRR capacity reservation with quarterly peak shaving.',
      },
    ]

    return (
      <div className="flex max-w-md flex-col gap-3 p-4">
        {options.map((opt) => (
          <Card
            key={opt.id}
            selectable
            selected={selected === opt.id}
            onClick={() => setSelected(opt.id)}
            className="p-4"
          >
            <div className="pr-6">
              <div className="flex items-center justify-between">
                <Text as="span" className="font-semibold text-sm text-(--text-default)">{opt.title}</Text>
                <Text as="span" mono className="text-numeric text-xs font-medium text-(--accent-text)">{opt.tariff}</Text>
              </div>
              <Text as="p" className="mt-1 text-xs text-(--text-soft)">{opt.desc}</Text>
            </div>
          </Card>
        ))}
      </div>
    )
  },
}

export const EnergyStats: Story = {
  name: 'CardStat (Energy KPIs)',
  render: () => (
    <div className="grid max-w-4xl grid-cols-1 gap-4 p-4 sm:grid-cols-2 lg:grid-cols-4">
      <Card>
        <CardContent className="p-5">
          <CardStat
            label="PV Generation"
            value="1,240"
            unit="kWp"
            sublabel="Today · Amsterdam"
            delta={12.4}
            tone="yellow"
            icon={<Sun />}
          />
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-5">
          <CardStat
            label="BESS Energy"
            value="2,400"
            unit="kWh"
            sublabel="SoC: 84.2%"
            delta={5.6}
            tone="success"
            icon={<BatteryCharging />}
          />
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-5">
          <CardStat
            label="Day-Ahead Price"
            value="84.20"
            unit="€/MWh"
            sublabel="EPEX Spot NL"
            trend="-14% vs avg"
            tone="blue"
            icon={<Zap />}
          />
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-5">
          <CardStat
            label="Heat Pump COP"
            value="3.84"
            sublabel="64.2 kWth thermal"
            tone="warning"
            icon={<Thermometer />}
          />
        </CardContent>
      </Card>
    </div>
  ),
}

export const States: Story = {
  name: 'States (Loading, Error, Empty)',
  render: () => (
    <div className="grid max-w-3xl grid-cols-1 gap-4 p-4 md:grid-cols-2">
      <Card loading loadingLabel="Fetching real-time telemetry…" />
      <Card
        error="Connection to Modbus Gateway NL-AMS-01 timed out"
        onRetry={() => alert('Retrying connection…')}
      />
      <Card empty="No active flexibility bids in SE3 market for this horizon" />
      <Card>
        <CardHeader action={<Button size="sm" variant="outline">Refresh</Button>}>
          <CardEyebrow>Live Monitoring</CardEyebrow>
          <CardTitle>District Inverter Feed</CardTitle>
          <CardDescription>Normal telemetry stream active.</CardDescription>
        </CardHeader>
        <CardContent>
          <Text as="p" mono className="text-numeric text-sm text-(--text-default)">Active power: 312.4 kW</Text>
        </CardContent>
      </Card>
    </div>
  ),
}
