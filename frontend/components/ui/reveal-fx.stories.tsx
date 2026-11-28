import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { RevealFx } from './reveal-fx'

const meta: Meta<typeof RevealFx> = {
  title: 'Effects/RevealFx',
  component: RevealFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof RevealFx>

export const OnScroll: Story = {
  render: () => (
    <div className="flex w-96 flex-col gap-3">
      {['24h flexibility schedule', 'Peak reduced 598 → 512 kW', '€ 3,180 saved in July'].map((line, i) => (
        <RevealFx key={line} delay={i * 0.12}>
          <div className="rounded-lg border border-(--border-subtle) bg-(--surface-bg) px-4 py-3 text-sm text-(--text-default)">{line}</div>
        </RevealFx>
      ))}
    </div>
  ),
}
