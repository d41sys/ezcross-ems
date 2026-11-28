import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { CrtFx } from './crt-fx'
import { Text } from './text'

const meta: Meta<typeof CrtFx> = {
  title: 'Effects/CrtFx',
  component: CrtFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof CrtFx>

export const ScadaTerminal: Story = {
  render: () => (
    <div className="max-w-md rounded-lg overflow-hidden border border-(--border-subtle) bg-black">
      <CrtFx scanlineOpacity={0.12} aberration flicker vignette phosphor className="p-6">
        <div className="font-mono text-xs text-green-400 space-y-1">
          <Text as="p" mono size="sm" weight="bold" className="tracking-wider text-green-400">[SCADA MODBUS RTU-01 ONLINE]</Text>
          <Text as="p" mono size="xs" className="text-green-400">FEEDER_A: 412.4 kW | 50.02 Hz | 0.98 PF</Text>
          <Text as="p" mono size="xs" className="text-green-400">FEEDER_B: 284.1 kW | 50.01 Hz | 0.99 PF</Text>
          <Text as="p" mono size="xs" className="text-green-400">BESS_INV: CHARGING @ 125.0 kW (SOC: 78%)</Text>
          <Text as="p" mono size="xs" className="text-yellow-400">&gt; OPTIMIZER STATUS: CONVERGED IN 142ms</Text>
        </div>
      </CrtFx>
    </div>
  ),
}

export const SubtleScanlines: Story = {
  render: () => (
    <div className="max-w-md rounded-lg overflow-hidden border border-(--border-subtle) bg-(--surface-canvas)">
      <CrtFx scanlineOpacity={0.05} aberration={false} flicker={false} vignette={false} phosphor={false} className="p-6">
        <Text as="span" variant="eyebrow">Telemetry Screen</Text>
        <Text as="h4" size="base" weight="semibold" tone="default" className="mt-1">Industrial Substation Monitor</Text>
        <Text as="p" variant="small" className="mt-0.5">Real-time RTU polling active</Text>
      </CrtFx>
    </div>
  ),
}
