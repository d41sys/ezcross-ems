import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Skeleton, SkeletonAvatar, SkeletonCard, SkeletonChart, SkeletonStat, SkeletonTable, SkeletonText } from './skeleton'
import { Text } from './text'

const meta: Meta<typeof Skeleton> = {
  title: 'Primitives/Display/Skeleton',
  component: Skeleton,
  tags: ['autodocs'],
  argTypes: {
    variant: {
      control: 'select',
      options: ['rectangular', 'circular', 'text'],
    },
  },
}

export default meta
type Story = StoryObj<typeof Skeleton>

export const AllVariants: Story = {
  render: () => (
    <div className="flex max-w-md flex-col gap-6 p-4">
      <div>
        <Text as="p" className="text-eyebrow text-(--text-muted) mb-2">TEXT LINES</Text>
        <div className="flex flex-col gap-2">
          <Skeleton variant="text" height={16} width="80%" />
          <Skeleton variant="text" height={16} width="60%" />
        </div>
      </div>

      <div>
        <Text as="p" className="text-eyebrow text-(--text-muted) mb-2">CIRCULAR (AVATAR / ICON)</Text>
        <div className="flex items-center gap-3">
          <Skeleton variant="circular" width={40} height={40} />
          <div className="flex flex-1 flex-col gap-2">
            <Skeleton variant="text" height={14} width="50%" />
            <Skeleton variant="text" height={12} width="30%" />
          </div>
        </div>
      </div>

      <div>
        <Text as="p" className="text-eyebrow text-(--text-muted) mb-2">RECTANGULAR (CARD / CHART EMBED)</Text>
        <Skeleton variant="rectangular" height={120} width="100%" />
      </div>
    </div>
  ),
}

export const CardPlaceholder: Story = {
  name: 'Asset Card Loading State',
  render: () => (
    <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-5 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <Skeleton variant="circular" width={32} height={32} />
        <Skeleton variant="text" width={64} height={20} />
      </div>
      <Skeleton variant="text" height={20} width="70%" />
      <Skeleton variant="text" height={14} width="90%" />
      <div className="pt-2 border-t border-(--border-subtle) flex justify-between">
        <Skeleton variant="text" height={14} width="40%" />
        <Skeleton variant="text" height={14} width="30%" />
      </div>
    </div>
  ),
}

export const Animations: Story = {
  render: () => (
    <div className="flex w-96 flex-col gap-5 p-4">
      {(['shimmer', 'pulse', 'none'] as const).map((animation) => (
        <div key={animation} className="flex flex-col gap-2">
          <Text as="span" className="text-eyebrow-sm text-(--text-muted)">{animation}</Text>
          <SkeletonText lines={2} animation={animation} />
        </div>
      ))}
    </div>
  ),
}

export const Presets: Story = {
  render: () => (
    <div className="grid w-[56rem] grid-cols-3 gap-5 p-4">
      <div className="flex flex-col gap-2">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">text</Text>
        <SkeletonText lines={4} />
      </div>
      <div className="flex flex-col gap-3">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">avatar</Text>
        <SkeletonAvatar />
        <SkeletonAvatar />
        <SkeletonAvatar />
      </div>
      <div className="flex flex-col gap-2">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">stat</Text>
        <SkeletonStat />
      </div>
      <div className="flex flex-col gap-2">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">card</Text>
        <SkeletonCard />
      </div>
      <div className="col-span-2 flex flex-col gap-2">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">chart</Text>
        <SkeletonChart />
      </div>
      <div className="col-span-3 flex flex-col gap-2">
        <Text as="span" className="text-eyebrow-sm text-(--text-muted)">table</Text>
        <SkeletonTable rows={4} columns={5} />
      </div>
    </div>
  ),
}
