import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Text } from './text'

const meta: Meta<typeof Text> = {
  title: 'Foundations/Typography',
  component: Text,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Text>

export const Scale: Story = {
  name: 'Complete Type Scale',
  render: () => (
    <div className="flex flex-col gap-6 max-w-2xl p-4">
      <div>
        <Text as="span" variant="eyebrow">Display</Text>
        <Text variant="display">District Flexibility Dispatch</Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Title</Text>
        <Text variant="title">Amsterdam Science Park Pilot</Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Heading</Text>
        <Text variant="heading">Rooftop Solar & BESS Storage</Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Subheading</Text>
        <Text variant="subheading">24-Hour Rolling Horizon Dispatch Schedule</Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Body</Text>
        <Text variant="body">
          The autonomous optimiser coordinates battery charge cycles with day-ahead spot market price dips to minimise net energy procurement costs while respecting transformer thermal ratings.
        </Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Small</Text>
        <Text variant="small">
          Last telemetry update received 2 minutes ago from TenneT balancing API gateway.
        </Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Caption</Text>
        <Text variant="caption">
          All timestamps in UTC+01:00 Central European Time.
        </Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Eyebrow</Text>
        <Text variant="eyebrow">Grid Connection · 10 kV MV Substation</Text>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Numeric</Text>
        <div className="flex gap-4">
          <Text variant="numeric" className="text-2xl font-bold">1,240 kWp</Text>
          <Text variant="numeric" className="text-2xl font-bold text-(--accent-text)">€84.20/MWh</Text>
          <Text variant="numeric" className="text-2xl font-bold text-(--status-yellow)">78.4% SoC</Text>
        </div>
      </div>

      <div>
        <Text as="span" variant="eyebrow">Code</Text>
        <div>
          <Text variant="code">POST /api/v1/simulations/run</Text>
        </div>
      </div>
    </div>
  ),
}

export const SemanticTags: Story = {
  name: 'Semantic As Prop',
  render: () => (
    <div className="flex flex-col gap-3 p-4">
      <Text as="h1" variant="title">Semantic H1 with title style</Text>
      <Text as="h2" variant="heading">Semantic H2 with heading style</Text>
      <Text as="p" variant="body">Semantic P with body style</Text>
      <Text as="span" variant="eyebrow">Semantic SPAN with eyebrow style</Text>
    </div>
  ),
}
