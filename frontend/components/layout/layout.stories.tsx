import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useEffect, useState } from 'react'
import { expect, screen, userEvent, waitFor, within } from 'storybook/test'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  PageHeader,
  Text,
} from '@/components/ui'
import {
  Breadcrumb,
  DashboardLoadingShell,
  DashboardPageShell,
  DashboardShell,
  DigiresLogo,
  EnvLoadingBar,
  HeaderStateProvider,
  PageSection,
  RouteError,
  RouteLoadingShell,
  TopBar,
  useHeaderState,
} from './index'
import { notificationsApi } from '../notifications/__fixtures__/notifications'
import { seedWorkspaceStore } from '../workspace/__fixtures__/workspaces'

/** Demo consumer for HeaderStateProvider showing dynamic TopBar/PageHeader sync */
function HeaderStateDemoConsumer() {
  const { title, parentTitle, meta, setHeaderState, clearHeaderState } = useHeaderState()

  return (
    <Card className="max-w-md">
      <CardHeader>
        <Text variant="eyebrow" tone="muted">Header State Context</Text>
        <CardTitle className="text-base">Breadcrumb route publishing</CardTitle>
        <CardDescription>Pages dispatch title and status metadata to the breadcrumb.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex items-center gap-2 rounded-md border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2 text-sm">
          {parentTitle && <Text tone="muted">{parentTitle} /</Text>}
          <Text className="font-semibold text-(--text-default)">{title ?? 'No title set'}</Text>
          {meta && (
            <Badge status={meta.toLowerCase()} size="sm">
              {meta}
            </Badge>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            onClick={() =>
              setHeaderState({
                title: 'Dispatch · 2030 scenario',
                parentTitle: 'Leidsche Rijn LEC',
                meta: 'Draft',
              })
            }
          >
            Set draft scenario
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              setHeaderState({
                title: 'Hyllie heat network',
                parentTitle: 'Malmö District',
                meta: 'Published',
              })
            }
          >
            Set published
          </Button>
          <Button size="sm" variant="ghost" onClick={clearHeaderState}>
            Clear
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

// ── Brand concepts ──────────────────────────────────────────────────────────
// Only the chosen concept (A, Twin Horizon) ships as <DigiresLogo>; B and C live here for review.

/** Concept marks share the shipped mark's 26-unit optical box so the three compare at equal weight. */
function BrandSection() {
  return (
    <section className="space-y-4" aria-label="Brand">
      <div>
        <Text variant="eyebrow" tone="muted">Brand</Text>
        <Text size="lg" className="font-semibold text-(--text-default)">DigiRES logo</Text>
        <Text size="sm" tone="soft">
          Designer artwork from <Text as="span" mono>public/brand/digires*.svg</Text>. The symbol and “RES” keep the
          brand greens; “Digi” follows the text colour, so the lockup works on light and dark surfaces.
        </Text>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card>
          <CardHeader>
            <Text variant="eyebrow" tone="muted">Lockup sizes</Text>
            <CardDescription>sm 20 · md 24 · lg 32 (auth, marketing) · xl 44; wordmark 18.</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col items-start gap-4">
            <DigiresLogo size="sm" />
            <DigiresLogo size="md" />
            <DigiresLogo size="lg" />
            <DigiresLogo size="xl" />
            <DigiresLogo variant="wordmark" size={18} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <Text variant="eyebrow" tone="muted">Mark</Text>
            <CardDescription>Symbol only: the top bar and favicon (app/icon.svg).</CardDescription>
          </CardHeader>
          <CardContent className="flex items-end gap-5">
            <DigiresLogo variant="mark" size={64} label={null} />
            <DigiresLogo variant="mark" size={32} label={null} />
            <DigiresLogo variant="mark" size={16} label={null} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <Text variant="eyebrow" tone="muted">Single colour</Text>
            <CardDescription>
              <Text as="span" mono>tone=&quot;mono&quot;</Text> paints everything in currentColor (print, on brand fills).
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col items-start gap-4">
            <DigiresLogo size="lg" tone="mono" />
            <div className="inline-flex rounded-md bg-(--interactive-primary-bg) p-3">
              <DigiresLogo size="lg" tone="mono" className="text-(--interactive-primary-text)" />
            </div>
            <div className="dark inline-flex rounded-md bg-(--graphite-950) p-3">
              <DigiresLogo size="lg" className="text-(--graphite-50)" />
            </div>
          </CardContent>
        </Card>
      </div>
    </section>
  )
}

function LayoutOverview() {
  const [errorCount, setErrorCount] = useState(0)

  useEffect(() => {
    const restore = seedWorkspaceStore()
    return () => restore()
  }, [])

  return (
    <div className="space-y-12 p-8">
      <BrandSection />

      {/* ── 1. Topbars & Breadcrumbs ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">Navigation Chrome</Text>
          <Text size="lg" className="font-semibold text-(--text-default)">
            TopBar &amp; Breadcrumb Hierarchy
          </Text>
          <Text size="sm" tone="soft">
            One 48 px bar: brand, page links, command search trigger, workspace switcher, agent, notifications and user avatar. The breadcrumb sits above the page content.
          </Text>
        </div>

        <div className="space-y-4 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-4">
          <div className="space-y-2">
            <Text size="sm" tone="muted" className="font-medium">1. Default Dashboard Topbar</Text>
            <div className="overflow-hidden rounded-md border border-(--border-subtle)">
              <TopBar userName="Elena Rossi" userEmail="elena.rossi@digires.eu" />
            </div>
          </div>

          <div className="space-y-2">
            <Text size="sm" tone="muted" className="font-medium">2. Breadcrumb above the page (publishes header state)</Text>
            <Breadcrumb variant="topbar" className="px-1" />
          </div>

          <div className="space-y-2">
            <Text size="sm" tone="muted" className="font-medium">3. Standalone Breadcrumb Trail</Text>
            <div className="overflow-hidden rounded-md border border-(--border-subtle)">
              <Breadcrumb variant="standalone" />
            </div>
          </div>
        </div>
      </section>

      {/* ── 2. Header state ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">Header State</Text>
          <Text size="lg" className="font-semibold text-(--text-default)">
            Title and status published by a page
          </Text>
          <Text size="sm" tone="soft">
            A page sets its title and status; the breadcrumb above it shows them.
          </Text>
        </div>
        <HeaderStateDemoConsumer />
      </section>

      {/* ── 3. Page Shells & Sections ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">Content Containers</Text>
          <Text size="lg" className="font-semibold text-(--text-default)">
            PageShell &amp; PageSection Primitives
          </Text>
          <Text size="sm" tone="soft">
            Every page uses one PageHeader contract. Top-level pages: title, description, pill actions. Detail/sub
            pages pass `back` and render one compact row: back link, separator, title.
          </Text>
        </div>

        <div className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg)">
          <DashboardPageShell
            header={
              <PageHeader
                back={{ href: '/forecasting', label: 'Forecasting' }}
                title="New forecast"
                description="Connect history, map the target, pick a model and decide when it runs."
                actions={<Button size="sm">Create forecast</Button>}
              />
            }
          >
            <Text size="sm" tone="soft">Detail page body.</Text>
          </DashboardPageShell>
        </div>

        <div className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg)">
          <DashboardPageShell
            header={
              <PageHeader
                title="Flexibility Markets"
                description="Day-ahead and intraday reserve commitments for connected LEC districts."
                eyebrow="Market Operations"
                actions={
                  <Button size="sm">Export Report</Button>
                }
              />
            }
          >
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <PageSection
                title="Active Bids"
                description="Current commitments on EPEX Spot NL and TenneT FCR-D."
                background="card"
              >
                <Text size="sm" tone="soft">
                  3 active bids totaling 4.2 MW capacity across Utrecht and Malmö assets.
                </Text>
              </PageSection>

              <PageSection
                title="Settlement Summary"
                description="Preliminary revenues calculated for current delivery period."
                background="subtle"
              >
                <Text size="sm" tone="soft">
                  Net margin: €14,280 (+8.4 % vs baseline dynamic tariff dispatch).
                </Text>
              </PageSection>
            </div>
          </DashboardPageShell>
        </div>
      </section>

      {/* ── 4. Feedback & Loading Shells ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow" tone="muted">Feedback States</Text>
          <Text size="lg" className="font-semibold text-(--text-default)">
            Loading Shells &amp; Error Boundaries
          </Text>
          <Text size="sm" tone="soft">
            Accessible skeletons with PageHeader presets, progress indicators, and self-contained error boundaries.
          </Text>
        </div>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div className="space-y-2">
            <Text size="sm" tone="muted" className="font-medium">Route Loading Skeleton</Text>
            <div className="h-[360px] overflow-hidden rounded-lg border border-(--border-subtle)">
              <RouteLoadingShell minHeight="min-h-[360px]" label="Loading market schedule" />
            </div>
          </div>

          <div className="space-y-2">
            <Text size="sm" tone="muted" className="font-medium">Environment Loading Progress</Text>
            <div className="h-[360px] overflow-hidden rounded-lg border border-(--border-subtle)">
              <EnvLoadingBar />
            </div>
          </div>

          <div className="space-y-2 lg:col-span-2">
            <Text size="sm" tone="muted" className="font-medium">Route Error Boundary</Text>
            <div className="rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-4">
              <RouteError
                error={new Error(`Failed to initialize solver worker (attempt ${errorCount + 1})`)}
                reset={() => setErrorCount((c) => c + 1)}
                label="Optimization Engine"
              />
            </div>
          </div>

          <div className="space-y-2 lg:col-span-2">
            <Text size="sm" tone="muted" className="font-medium">Dashboard Layout Skeleton</Text>
            <div className="h-[480px] overflow-hidden rounded-lg border border-(--border-subtle)">
              <DashboardLoadingShell label="Loading system dashboard" />
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}

const meta: Meta = {
  title: 'Features/Layout',
  parameters: {
    layout: 'fullscreen',
    mockApi: notificationsApi(),
    nextjs: {
      appDirectory: true,
      navigation: { pathname: '/dashboard/environments/42/simulations' },
    },
  },
}

export default meta

/**
 * Play: header state → breadcrumb title + status badge, route-error retry.
 */
export const Overview: StoryObj = {
  render: () => (
    <HeaderStateProvider>
      <LayoutOverview />
    </HeaderStateProvider>
  ),
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)

    await step('Header state publishes title and status to the breadcrumb', async () => {
      await userEvent.click(canvas.getByRole('button', { name: 'Set draft scenario' }))
      const breadcrumb = canvas.getAllByRole('navigation', { name: 'Breadcrumb' })[0]
      await expect(within(breadcrumb).getByText('Dispatch · 2030 scenario')).toBeVisible()
      await expect(within(breadcrumb).getByText('Draft')).toBeVisible()
    })

    await step('Route error retry calls reset', async () => {
      await userEvent.click(canvas.getByRole('button', { name: 'Retry' }))
      await expect(await canvas.findByText(/attempt 2\)/)).toBeVisible()
    })
  },
}

function TopBarFrame() {
  return (
    <HeaderStateProvider>
      <div className="p-8">
        <div className="overflow-hidden rounded-md border border-(--border-subtle)">
          <TopBar userName="Elena Rossi" userEmail="elena.rossi@digires.eu" />
        </div>
      </div>
    </HeaderStateProvider>
  )
}

/** Topbar menus: user menu, workspace switcher, then the notifications popover left open. */
export const TopBarMenus: StoryObj = {
  render: () => <TopBarFrame />,
  beforeEach: () => seedWorkspaceStore(),
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)
    await step('User menu: identity, workspace, theme switch, links, sign out', async () => {
      await userEvent.click(canvas.getByRole('button', { name: 'User menu' }))
      const menu = within(await screen.findByRole('menu'))
      await expect(menu.getByText('elena.rossi@digires.eu')).toBeVisible()
      await expect(menu.getByRole('radiogroup', { name: 'Theme' })).toBeVisible()
      await expect(menu.getByRole('menuitem', { name: /settings/i })).toBeVisible()
      await expect(menu.getByRole('menuitem', { name: /sign out/i })).toBeVisible()
      await userEvent.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
    })

    await step('Workspace switcher', async () => {
      await userEvent.click(canvas.getByRole('button', { name: 'Switch workspace' }))
      await expect(await screen.findByText('Workspaces')).toBeInTheDocument()
      await userEvent.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
    })

    await step('Notifications popover', async () => {
      await userEvent.click(await canvas.findByRole('button', { name: /notifications, \d+ unread/i }))
      await expect(await screen.findByRole('dialog')).toBeInTheDocument()
    })
  },
}

function FullShellDemo() {
  return (
    <DashboardShell userName="Elena Rossi" userEmail="elena.rossi@digires.eu">
      <DashboardPageShell
        header={
          <PageHeader
            title="District Energy Hub"
            description="Leidsche Rijn LEC system topology and live flexibility dispatch."
            eyebrow="Workspace / Environments"
            actions={<Button size="sm">Run Simulation</Button>}
          />
        }
      >
        <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
          <Card>
            <CardHeader>
              <Text variant="eyebrow" tone="muted">Generation</Text>
              <CardTitle>Rooftop PV</CardTitle>
            </CardHeader>
            <CardContent>
              <Text size="lg" className="font-semibold text-(--text-default)">1,240 kWp</Text>
              <Text size="sm" tone="soft">820 kW active generation</Text>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <Text variant="eyebrow" tone="muted">Storage</Text>
              <CardTitle>BESS Battery</CardTitle>
            </CardHeader>
            <CardContent>
              <Text size="lg" className="font-semibold text-(--text-default)">2.4 MWh</Text>
              <Text size="sm" tone="soft">68% state of charge</Text>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <Text variant="eyebrow" tone="muted">Thermal</Text>
              <CardTitle>Heat Pumps</CardTitle>
            </CardHeader>
            <CardContent>
              <Text size="lg" className="font-semibold text-(--text-default)">3.5 MWth</Text>
              <Text size="sm" tone="soft">COP 3.42 nominal</Text>
            </CardContent>
          </Card>
        </div>
      </DashboardPageShell>
    </DashboardShell>
  )
}

/** Workspace route (the environment editor draws its own chrome), so the top bar shows its current link. */
export const FullShell: StoryObj = {
  render: () => <FullShellDemo />,
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
  },
}

/** AI agent drawer opened from the topbar. */
export const AgentDrawerOpen: StoryObj = {
  render: () => <FullShellDemo />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Open AI agent' }))
    await expect(await screen.findByRole('dialog', { name: 'AI Agent' })).toBeInTheDocument()
  },
}
