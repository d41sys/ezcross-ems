import type { ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, screen, userEvent, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { WorkspaceSwitcher } from './workspace-switcher'
import { WorkspacesClient, WorkspacesSkeleton } from './workspaces-client'
import {
  invitesFixture,
  membersFixture,
  seedWorkspaceStore,
  workspacesFixture,
} from './__fixtures__/workspaces'

const workspacesApi = {
  '/members': membersFixture,
  '/invites': invitesFixture,
  '/workspaces': workspacesFixture,
}

async function openSwitcher(canvasElement: HTMLElement) {
  await userEvent.click(within(canvasElement).getByRole('button', { name: /switch workspace/i }))
  await screen.findByRole('menu')
}

function Section({
  title,
  description,
  children,
}: {
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">{title}</Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

/** The /workspaces page at full width. */
function WorkspacesPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col p-8">
      <WorkspacesClient token="storybook-token" />
    </div>
  )
}

/** Switcher stage: room below the trigger for the open menu. */
function SwitcherStage() {
  return (
    <div className="flex min-h-[420px] justify-end p-8">
      <WorkspaceSwitcher />
    </div>
  )
}

const meta: Meta<typeof WorkspacesClient> = {
  title: 'Features/Workspace',
  component: WorkspacesClient,
  tags: ['autodocs'],
  parameters: {
    layout: 'fullscreen',
    mockApi: workspacesApi,
  },
  beforeEach: () => seedWorkspaceStore(workspacesFixture, 1),
}

export default meta
type Story = StoryObj<typeof WorkspacesClient>

/**
 * The workspace switcher, the /workspaces page (workspace list → active workspace
 * summary → Members / Invites / Settings) and its loading skeleton.
 */
export const Overview: Story = {
  render: () => (
    <div className="mx-auto flex max-w-7xl flex-col gap-12 p-8">
      <Section
        title="Workspace switcher"
        description="The top-bar trigger. No press scale: selectors stay still."
      >
        <WorkspaceSwitcher />
      </Section>

      <Section
        title="Workspaces page"
        description="Pick the active workspace on the left; manage its members, invites and settings on the right."
      >
        <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-bg) p-6">
          <WorkspacesClient token="storybook-token" />
        </div>
      </Section>

      <Section title="Loading" description="Layout-matched skeleton while workspaces load.">
        <div className="rounded-lg border border-(--border-default) bg-(--surface-bg) p-6">
          <WorkspacesSkeleton />
        </div>
      </Section>
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('tab', { name: /members/i }))
    await expect(await canvas.findByText('sanne@energiecooperatie-utrecht.nl')).toBeInTheDocument()
    await expect(canvas.getByRole('radio', { name: 'Utrecht Energiecoöperatie' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
  },
}

/** Menu open with NL / SE / BE workspaces, active one checked. */
export const SwitcherMenuOpen: Story = {
  render: () => <SwitcherStage />,
  play: async ({ canvasElement }) => openSwitcher(canvasElement),
}

/** Gent selected as the active workspace. */
export const SwitcherOtherWorkspaceActive: Story = {
  beforeEach: () => seedWorkspaceStore(workspacesFixture, 3),
  render: () => <SwitcherStage />,
  play: async ({ canvasElement }) => {
    await openSwitcher(canvasElement)
    await expect(screen.getByRole('menuitem', { name: /gent oude dokken/i })).toHaveAttribute(
      'aria-current',
      'true',
    )
  },
}

/** No workspaces loaded yet. */
export const SwitcherEmpty: Story = {
  beforeEach: () => seedWorkspaceStore([], null),
  render: () => <SwitcherStage />,
  play: async ({ canvasElement }) => {
    await openSwitcher(canvasElement)
    await screen.findByText(/no workspaces yet/i)
  },
}

export const InvitesTab: Story = {
  render: () => <WorkspacesPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('tab', { name: /invites/i }))
    await canvas.findByText('grid.ops@stedin.nl')
  },
}

export const NoMembersOrInvites: Story = {
  parameters: {
    mockApi: { '/members': [], '/invites': [], '/workspaces': workspacesFixture },
  },
  render: () => <WorkspacesPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('tab', { name: /members/i }))
    await canvas.findByText(/no members yet/i)
  },
}

export const SettingsTab: Story = {
  render: () => <WorkspacesPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('tab', { name: /settings/i }))
    const name = await canvas.findByLabelText('Workspace name')
    await userEvent.type(name, ' Noord')
    await expect(canvas.getByRole('button', { name: /save changes/i })).toBeEnabled()
  },
}

export const CreateDialogOpen: Story = {
  render: () => <WorkspacesPage />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /new workspace/i }))
    await userEvent.type(await screen.findByLabelText('New workspace name'), 'Antwerpen Nieuw Zuid')
  },
}

/** First run: no workspaces at all. */
export const NoWorkspaces: Story = {
  beforeEach: () => seedWorkspaceStore([], null),
  parameters: { mockApi: { '/workspaces': [], '/members': [], '/invites': [] } },
  render: () => <WorkspacesPage />,
}
