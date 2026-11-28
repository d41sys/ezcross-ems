import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Kbd, KbdGroup } from './kbd'
import { Text } from './text'

const meta: Meta<typeof Kbd> = {
  title: 'Primitives/Display/Kbd',
  component: Kbd,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Kbd>

export const SingleKey: Story = {
  args: {
    children: '⌘',
  },
}

export const CommonKeys: Story = {
  render: () => (
    <div className="flex flex-wrap items-center gap-2 p-4">
      <Kbd>⌘</Kbd>
      <Kbd>Ctrl</Kbd>
      <Kbd>⌥</Kbd>
      <Kbd>⇧</Kbd>
      <Kbd>Enter</Kbd>
      <Kbd>Esc</Kbd>
      <Kbd>Tab</Kbd>
      <Kbd>Space</Kbd>
    </div>
  ),
}

export const KeyCombos: Story = {
  render: () => (
    <div className="flex flex-col gap-3 p-4 text-sm text-(--text-soft) w-96">
      <div className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3">
        <Text as="span">Run 24h MILP Simulation</Text>
        <KbdGroup>
          <Kbd>⌘</Kbd>
          <Kbd>Enter</Kbd>
        </KbdGroup>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3">
        <Text as="span">Search Asset Palette</Text>
        <KbdGroup>
          <Kbd>⌘</Kbd>
          <Kbd>K</Kbd>
        </KbdGroup>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3">
        <Text as="span">Export CSV Dispatch Report</Text>
        <KbdGroup>
          <Kbd>⌘</Kbd>
          <Kbd>⇧</Kbd>
          <Kbd>E</Kbd>
        </KbdGroup>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3">
        <Text as="span">Close Telemetry Modal</Text>
        <Kbd>Esc</Kbd>
      </div>
    </div>
  ),
}
