import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Avatar,
  AvatarGroup,
  AvatarLabel,
} from './avatar'
import { Text } from './text'

const meta: Meta<typeof Avatar> = {
  title: 'Primitives/Display/Avatar',
  component: Avatar,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Avatar>

export const Default: Story = {
  render: () => (
    <div className="flex items-center gap-4 p-4">
      <Avatar name="Jan de Vries" size="xs" />
      <Avatar name="Sofia Lind" size="sm" />
      <Avatar name="Elena Rossi" size="md" />
      <Avatar name="Astrid Berg" size="lg" />
      <Avatar name="Lars Thomsen" size="xl" />
    </div>
  ),
}

export const Group: Story = {
  name: 'AvatarGroup (Hover Tooltip)',
  render: () => {
    const USERS = [
      { name: 'Jan de Vries (NL Grid)' },
      { name: 'Sofia Lind (SE Dispatch)' },
      { name: 'Elena Rossi (IT Flexibility)' },
      { name: 'Marc Dupont (BE Aggregator)' },
      { name: 'Astrid Berg (Nordic Hydro)' },
    ]

    return (
      <div className="flex flex-col gap-6 p-4">
        <div>
          <Text as="p" className="text-eyebrow text-(--text-muted) mb-2">Group with Tooltip on Hover</Text>
          <AvatarGroup avatars={USERS} limit={3} size="md" />
        </div>
        <div>
          <Text as="p" className="text-eyebrow text-(--text-muted) mb-2">Compact Sm Group</Text>
          <AvatarGroup avatars={USERS} limit={4} size="sm" />
        </div>
      </div>
    )
  },
}

export const Label: Story = {
  name: 'AvatarLabel (User Info)',
  render: () => (
    <div className="flex flex-col gap-4 max-w-sm p-4">
      <AvatarLabel
        name="Jan de Vries"
        subtitle="System Modeler · TenneT NL"
        tagProps={{ label: 'Admin' }}
      />
      <AvatarLabel
        interactive
        name="Sofia Lind"
        subtitle="Svenska kraftnät · SE3 Dispatcher"
        tagProps={{ label: 'Operator' }}
      />
      <AvatarLabel
        loading
        name="Loading User"
      />
    </div>
  ),
}
