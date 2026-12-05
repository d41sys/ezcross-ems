import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Sun, BatteryCharging, Flame, Network } from '@/components/ui/solar-icons'
import { Tabs, TabsContent, TabsList, TabsTrigger } from './tabs'
import { Text } from './text'

const meta: Meta<typeof Tabs> = {
  title: 'Primitives/Navigation/Tabs',
  component: Tabs,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Tabs>

export const WithIcons: Story = {
  render: () => (
    <div className="w-[520px] p-4">
      <Tabs defaultValue="pv">
        <TabsList>
          <TabsTrigger value="pv" icon={Sun}>
            Solar PV (150 kWp)
          </TabsTrigger>
          <TabsTrigger value="bess" icon={BatteryCharging}>
            BESS (250 kWh)
          </TabsTrigger>
          <TabsTrigger value="hp" icon={Flame}>
            Heat Pump
          </TabsTrigger>
          <TabsTrigger value="grid" icon={Network}>
            Grid Intertie
          </TabsTrigger>
        </TabsList>
        <TabsContent value="pv" className="p-4 rounded-lg border border-(--border-subtle) bg-(--surface-bg) text-sm">
          Solar generation peak expected at 13:30 (142.4 kW). Zero curtailment required today.
        </TabsContent>
        <TabsContent value="bess" className="p-4 rounded-lg border border-(--border-subtle) bg-(--surface-bg) text-sm">
          Battery state of charge: 74% (185 kWh). Discharging scheduled at evening peak (18:00-20:00).
        </TabsContent>
        <TabsContent value="hp" className="p-4 rounded-lg border border-(--border-subtle) bg-(--surface-bg) text-sm">
          Heat pump COP: 3.8. Flow temperature: 48°C. Thermal storage buffering active.
        </TabsContent>
        <TabsContent value="grid" className="p-4 rounded-lg border border-(--border-subtle) bg-(--surface-bg) text-sm">
          Net import: 12.4 kW. Day-ahead spot price: 68.40 €/MWh.
        </TabsContent>
      </Tabs>
    </div>
  ),
}

export const Default: Story = {
  render: () => (
    <div className="w-[520px] p-4">
      <Tabs defaultValue="overview">
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="pv">Solar</TabsTrigger>
          <TabsTrigger value="bess">Storage</TabsTrigger>
          <TabsTrigger value="hp">Thermal</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="pt-4 text-sm text-(--text-soft)">
          Portfolio self-sufficiency <Text as="span" mono>84.2%</Text> · carbon intensity{' '}
          <Text as="span" mono>48 gCO₂/kWh</Text>.
        </TabsContent>
        <TabsContent value="pv" className="pt-4 text-sm text-(--text-soft)">
          Generation <Text as="span" mono>450.8 kWh</Text> today.
        </TabsContent>
        <TabsContent value="bess" className="pt-4 text-sm text-(--text-soft)">
          <Text as="span" mono>1.2</Text> equivalent full cycles elapsed.
        </TabsContent>
        <TabsContent value="hp" className="pt-4 text-sm text-(--text-soft)">
          Building temperature held at <Text as="span" mono>21.5 °C</Text>.
        </TabsContent>
      </Tabs>
    </div>
  ),
}

export const Small: Story = {
  render: () => (
    <div className="w-[420px] p-4">
      <Tabs defaultValue="day">
        <TabsList>
          <TabsTrigger value="day" size="sm">Day</TabsTrigger>
          <TabsTrigger value="week" size="sm">Week</TabsTrigger>
          <TabsTrigger value="month" size="sm">Month</TabsTrigger>
        </TabsList>
      </Tabs>
    </div>
  ),
}

export const IconOnly: Story = {
  render: () => (
    <div className="p-4">
      <Tabs defaultValue="pv">
        <TabsList>
          <TabsTrigger value="pv" icon={Sun} aria-label="Solar PV generation" />
          <TabsTrigger value="bess" icon={BatteryCharging} aria-label="Battery storage" />
          <TabsTrigger value="hp" icon={Flame} aria-label="Heat pump" />
          <TabsTrigger value="grid" icon={Network} aria-label="Grid connection" />
        </TabsList>
      </Tabs>
    </div>
  ),
}
