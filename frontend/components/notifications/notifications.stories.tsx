import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, screen, userEvent, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { NotificationBell } from './notification-bell'
import { notificationsApi, notificationsFixture } from './__fixtures__/notifications'

async function openCentre(canvasElement: HTMLElement, name: RegExp) {
  await userEvent.click(await within(canvasElement).findByRole('button', { name }))
}

/** Bell pinned top-right like the topbar, with room for the popover below it. */
function BellStage({ caption }: { caption: string }) {
  return (
    <div className="flex min-h-[640px] flex-col gap-6 p-8">
      <div className="flex max-w-xl flex-col gap-1">
        <Text variant="eyebrow">Notification centre</Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {caption}
        </Text>
      </div>
      <div className="flex justify-end rounded-lg border border-(--border-default) bg-(--surface-bg) px-4 py-2">
        <NotificationBell />
      </div>
    </div>
  )
}

const meta: Meta<typeof NotificationBell> = {
  title: 'Features/Notifications',
  component: NotificationBell,
  tags: ['autodocs'],
  parameters: {
    layout: 'fullscreen',
    mockApi: notificationsApi(),
  },
}

export default meta
type Story = StoryObj<typeof NotificationBell>

/**
 * Open centre: header with "Mark all read", All / Unread filter, day groups
 * (Today / Yesterday / Earlier), type icon, relative time and unread dots.
 * Hover a row for the per-item "Mark as read" and "Open" actions.
 */
const overviewTime = new Date(2026, 11, 2, 0, 1).getTime()

export const Overview: Story = {
  parameters: { mockApi: notificationsApi(notificationsFixture(new Date(overviewTime))) },
  beforeEach: () => {
    // Pin the fixture and relative date labels to the first minutes after midnight.
    const RealDate = globalThis.Date
    globalThis.Date = new Proxy(RealDate, {
      construct: (target, args) => Reflect.construct(target, args.length ? args : [overviewTime]),
      get: (target, key) => key === 'now' ? () => overviewTime : Reflect.get(target, key),
    })
    return () => { globalThis.Date = RealDate }
  },
  render: () => (
    <BellStage caption="Topbar bell with unread counter. The popover groups run updates by day; hover a row for per-item actions." />
  ),
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /notifications, 3 unread/i)
    const today = within(await screen.findByRole('region', { name: 'Today' }))
    const yesterday = within(screen.getByRole('region', { name: 'Yesterday' }))
    const earlier = within(screen.getByRole('region', { name: 'Earlier' }))
    await expect(today.getByText(/simulation finished/i)).toBeInTheDocument()
    await expect(yesterday.getByText(/lotte peeters joined/i)).toBeInTheDocument()
    await expect(earlier.getByText(/dataset imported/i)).toBeInTheDocument()
  },
}

/** Unread filter hides read items (Lotte's join and the dataset import). */
export const UnreadFilter: Story = {
  render: () => <BellStage caption="Unread filter: only the three unread run updates remain." />,
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /notifications, 3 unread/i)
    await userEvent.click(await screen.findByRole('radio', { name: /unread/i }))
    await expect(screen.queryByText(/lotte peeters joined/i)).not.toBeInTheDocument()
    await expect(screen.getByText(/optimization run failed/i)).toBeInTheDocument()
  },
}

/** Everything read: no counter, "Mark all read" disabled, Unread filter shows the caught-up state. */
export const AllRead: Story = {
  parameters: {
    mockApi: notificationsApi(notificationsFixture().map((item) => ({ ...item, read: true }))),
  },
  render: () => <BellStage caption="All notifications read." />,
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /none unread/i)
    await userEvent.click(await screen.findByRole('radio', { name: /unread/i }))
    await screen.findByText(/all caught up/i)
  },
}

export const Empty: Story = {
  parameters: { mockApi: notificationsApi([]) },
  render: () => <BellStage caption="No notifications have been created for this user yet." />,
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /none unread/i)
    await screen.findByText(/no notifications yet/i)
  },
}

export const Error: Story = {
  parameters: {
    mockApi: {
      '/notifications': { status: 500, body: { detail: 'Notification service unavailable' } },
    },
  },
  render: () => <BellStage caption="The notification service failed to respond." />,
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /none unread/i)
    await expect(await within(await screen.findByRole('dialog')).findByRole('alert')).toBeInTheDocument()
  },
}

/** Requests never settle: skeleton rows while loading. */
export const Loading: Story = {
  parameters: { apiPending: true },
  render: () => <BellStage caption="First load in flight." />,
  play: async ({ canvasElement }) => {
    await openCentre(canvasElement, /none unread/i)
    await screen.findByLabelText(/loading notifications/i)
  },
}

/** More than 99 unread collapses to "99+". */
export const Overflow: Story = {
  parameters: {
    mockApi: notificationsApi(
      Array.from({ length: 120 }, (_, index) => ({
        ...notificationsFixture()[index % 3],
        id: 1000 + index,
        read: false,
      })),
    ),
  },
  render: () => <BellStage caption="Counter caps at 99+." />,
}
