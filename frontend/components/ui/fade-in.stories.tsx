import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import * as React from 'react'
import { FadeIn, StaggerList, StaggerItem } from './fade-in'
import { Text } from './text'
import { Card, CardContent } from './card'

const meta: Meta<typeof FadeIn> = {
  title: 'Effects/FadeIn',
  component: FadeIn,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof FadeIn>

export const DirectionUp: Story = {
  render: () => (
    <div className="p-8 max-w-md">
      <FadeIn direction="up">
        <div className="p-5 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
          <Text as="span" variant="eyebrow">Fade In Up</Text>
          <Text as="h4" size="base" weight="semibold" tone="default" className="mt-1">
            District Solar PV Generation
          </Text>
          <Text as="p" variant="small" className="mt-1">
            Revealed smoothly on scroll into viewport.
          </Text>
        </div>
      </FadeIn>
    </div>
  ),
}

export const StaggeredDelay: Story = {
  render: () => (
    <div className="p-8 flex flex-col gap-3 max-w-md">
      <FadeIn direction="up" delay={0}>
        <div className="p-3 rounded-md border border-(--border-subtle) bg-(--surface-canvas)">
          <Text as="span" size="xs" weight="medium" tone="default">Card 1: Baseline Load Data</Text>
        </div>
      </FadeIn>
      <FadeIn direction="up" delay={150}>
        <div className="p-3 rounded-md border border-(--border-subtle) bg-(--surface-canvas)">
          <Text as="span" size="xs" weight="medium" tone="default">Card 2: Battery Storage Trajectory</Text>
        </div>
      </FadeIn>
      <FadeIn direction="up" delay={300}>
        <div className="p-3 rounded-md border border-(--border-subtle) bg-(--surface-canvas)">
          <Text as="span" size="xs" weight="medium" tone="default">Card 3: Heat Pump Flexibility Limits</Text>
        </div>
      </FadeIn>
    </div>
  ),
}

export const StaggerListExample: Story = {
  render: () => (
    <div className="p-8 max-w-md">
      <Text variant="eyebrow" size="xs" tone="muted" className="mb-3 block">
        StaggerList with StaggerItem
      </Text>
      <StaggerList className="flex flex-col gap-2.5" staggerDelay={0.08}>
        {['Feeder 1 — 11kV Substation', 'Feeder 2 — Commercial Zone', 'Feeder 3 — Residential LEC'].map((item) => (
          <StaggerItem key={item}>
            <Card>
              <CardContent className="p-3 flex items-center justify-between">
                <Text size="sm" weight="medium">{item}</Text>
                <Text variant="numeric" size="xs" tone="muted">Active</Text>
              </CardContent>
            </Card>
          </StaggerItem>
        ))}
      </StaggerList>
    </div>
  ),
}
