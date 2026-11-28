import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Link } from './link'
import { Text } from './text'

const meta: Meta<typeof Link> = {
  title: 'Primitives/Actions/Link',
  component: Link,
  parameters: {
    layout: 'centered',
  },
  argTypes: {
    variant: { control: 'inline-radio', options: ['default', 'subtle', 'muted'] },
    size: { control: 'inline-radio', options: ['sm', 'md', 'lg'] },
    animation: { control: 'select', options: ['default', 'grow', 'slide', 'center', 'highlight', 'arrow', 'none'] },
  },
}

export default meta
type Story = StoryObj<typeof Link>

export const Default: Story = {
  args: {
    href: '/experiments/wizard',
    children: 'Configure new energy simulation',
  },
}

export const External: Story = {
  args: {
    href: 'https://transparency.entsoe.eu',
    children: 'ENTSO-E transparency platform',
  },
}

export const Variants: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Link href="#">Default — EPEX Spot day-ahead results</Link>
      <Link href="#" variant="subtle">
        Subtle — inverter serial numbers
      </Link>
      <Link href="#" variant="muted">
        Muted — archived documentation
      </Link>
    </div>
  ),
}

export const Sizes: Story = {
  render: () => (
    <div className="flex flex-col gap-3 p-4">
      <Link href="#" size="sm">
        Small link
      </Link>
      <Link href="#" size="md">
        Medium link
      </Link>
      <Link href="#" size="lg">
        Large link
      </Link>
    </div>
  ),
}

export const InlineInText: Story = {
  render: () => (
    <Text className="max-w-md">
      Day-ahead prices are sourced from the{' '}
      <Link href="https://transparency.entsoe.eu">ENTSO-E platform</Link> and refreshed every hour. Review the{' '}
      <Link href="/docs/markets" variant="subtle">
        market documentation
      </Link>{' '}
      for settlement rules.
    </Text>
  ),
}

export const AnimationGallery: Story = {
  name: 'Animation Gallery (All Hover/Focus Styles)',
  render: () => (
    <div className="flex flex-col gap-6 p-6 max-w-lg">
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Grow from left (default)</Text>
        <Link href="#" animation="grow">Underline grows from left edge</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Slide in & out</Text>
        <Link href="#" animation="slide">Underline slides in from left and exits right</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Center expand</Text>
        <Link href="#" animation="center">Underline expands symmetrically from center</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Highlight sweep</Text>
        <Link href="#" animation="highlight">Soft accent surface background sweep</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Arrow nudge (internal)</Text>
        <Link href="#" animation="arrow">Internal link with nudging right arrow</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">Arrow nudge (external)</Text>
        <Link href="https://example.com" animation="arrow">External link with nudging up-right arrow</Link>
      </div>
      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" tone="muted">None (color transition only)</Text>
        <Link href="#" animation="none">Static link with no motion</Link>
      </div>
    </div>
  ),
}
