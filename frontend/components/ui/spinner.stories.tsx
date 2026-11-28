import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Spinner } from './spinner'
import { Text } from './text'

const meta: Meta<typeof Spinner> = {
  title: 'Primitives/Feedback/Spinner',
  component: Spinner,
  tags: ['autodocs'],
  argTypes: {
    size: {
      control: 'select',
      options: ['xs', 's', 'm', 'l', 'xl'],
    },
  },
}

export default meta
type Story = StoryObj<typeof Spinner>

export const Default: Story = {
  render: () => (
    <div className="p-4">
      <Spinner size="m" />
    </div>
  ),
}

export const AllSizes: Story = {
  name: 'All Sizes',
  render: () => (
    <div className="flex items-center gap-6 p-4">
      <div className="flex flex-col items-center gap-2">
        <Spinner size="xs" />
        <Text as="span" variant="eyebrow">XS (12px)</Text>
      </div>
      <div className="flex flex-col items-center gap-2">
        <Spinner size="s" />
        <Text as="span" variant="eyebrow">S (16px)</Text>
      </div>
      <div className="flex flex-col items-center gap-2">
        <Spinner size="m" />
        <Text as="span" variant="eyebrow">M (20px)</Text>
      </div>
      <div className="flex flex-col items-center gap-2">
        <Spinner size="l" />
        <Text as="span" variant="eyebrow">L (32px)</Text>
      </div>
      <div className="flex flex-col items-center gap-2">
        <Spinner size="xl" />
        <Text as="span" variant="eyebrow">XL (40px)</Text>
      </div>
    </div>
  ),
}

export const WithLabel: Story = {
  name: 'With Inline Label',
  render: () => (
    <div className="p-4">
      <Spinner size="s" label="Optimizing thermal storage dispatch…" />
    </div>
  ),
}

export const CenteredContainer: Story = {
  name: 'Centered Loading Spinner',
  render: () => (
    <div className="max-w-md rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-4">
      <Spinner size="l" center label="Fetching hourly spot prices from ENTSO-E…" />
    </div>
  ),
}

const VARIANTS = [
  ['matrix', 'Solving MILP'],
  ['orbit', 'Syncing meters'],
  ['bars', 'Forecasting load'],
  ['pulse', 'Waiting for gateway'],
  ['dots', 'Agent is thinking'],
  ['ring', 'Uploading CSV'],
  ['wave', 'Streaming telemetry'],
  ['quad', 'Building scenario grid'],
  ['dual', 'Reconciling tariffs'],
  ['line', 'Importing EPEX prices'],
  ['clock', 'Scheduled run pending'],
  ['flip', 'Switching dispatch mode'],
] as const

export const Variants: Story = {
  render: () => (
    <div className="grid grid-cols-3 gap-x-10 gap-y-8 p-6">
      {VARIANTS.map(([variant, label]) => (
        <div key={variant} className="flex flex-col items-center gap-3">
          <Spinner variant={variant} size="lg" ariaLabel={label} />
          <Text as="span" className="text-eyebrow-sm text-(--text-muted)">{variant}</Text>
          <Text as="span" variant="small" tone="soft">{label}</Text>
        </div>
      ))}
    </div>
  ),
}

export const VariantSizes: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-6">
      {VARIANTS.map(([variant]) => (
        <div key={variant} className="flex items-center gap-5">
          <Text as="span" className="w-14 text-eyebrow-sm text-(--text-muted)">{variant}</Text>
          {(['xs', 'sm', 'md', 'lg', 'xl'] as const).map((size) => (
            <Spinner key={size} variant={variant} size={size} />
          ))}
        </div>
      ))}
    </div>
  ),
}
