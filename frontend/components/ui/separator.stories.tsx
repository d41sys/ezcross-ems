import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Separator } from './separator'
import { Text } from './text'

const meta: Meta<typeof Separator> = {
  title: 'Primitives/Display/Separator',
  component: Separator,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Separator>

export const Horizontal: Story = {
  render: () => (
    <div className="max-w-md space-y-3 p-4">
      <div>
        <Text as="h4" className="text-sm font-medium leading-none text-(--text-default)">District Energy System</Text>
        <Text as="p" className="text-xs text-(--text-soft) mt-1">Multi-vector flexibility planning framework.</Text>
      </div>
      <Separator />
      <div className="flex h-5 items-center space-x-4 text-xs text-(--text-soft)">
        <Text as="span">Topology</Text>
        <Separator orientation="vertical" />
        <Text as="span">Scenarios</Text>
        <Separator orientation="vertical" />
        <Text as="span">KPIs</Text>
      </div>
    </div>
  ),
}

const SEPARATOR_VARIANTS = ['solid', 'strong', 'dashed', 'dotted', 'fade', 'double', 'dots'] as const

export const Variants: Story = {
  render: () => (
    <div className="flex max-w-md flex-col gap-6 p-4">
      {SEPARATOR_VARIANTS.map((variant) => (
        <div key={variant} className="flex flex-col gap-2">
          <Text as="span" className="text-eyebrow-sm text-(--text-muted)">{variant}</Text>
          <Separator variant={variant} />
        </div>
      ))}
    </div>
  ),
}

export const WithLabel: Story = {
  render: () => (
    <div className="flex max-w-md flex-col gap-6 p-4">
      <Separator label="or continue with" />
      <Separator label="24 Sep 2026" variant="dashed" />
      <Separator label="Storage" labelAlign="start" variant="strong" />
      <Separator label="Grid" labelAlign="end" variant="fade" />
    </div>
  ),
}

export const VerticalVariants: Story = {
  render: () => (
    <div className="flex h-12 items-center gap-5 p-4 text-xs text-(--text-soft)">
      {SEPARATOR_VARIANTS.map((variant) => (
        <div key={variant} className="flex h-full items-center gap-5">
          <Text as="span" className="text-eyebrow-sm text-(--text-muted)">{variant}</Text>
          <Separator orientation="vertical" variant={variant} />
        </div>
      ))}
    </div>
  ),
}
