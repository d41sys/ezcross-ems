import type { ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { DemoCountryFilter } from './demo-country-filter'
import { DemoEuropeMap } from './demo-europe-map'
import { DemoSiteCard } from './demo-site-card'
import { DemoSiteSpecs } from './demo-site-specs'
import { DemoSitesContent } from './demo-sites-content'
import { demoSites, siteConfigs, siteWithoutKpis } from './__fixtures__/demo-sites'

const meta: Meta = {
  title: 'Features/Demos',
  parameters: { layout: 'fullscreen', mockApi: { '/demos/configs': siteConfigs } },
}

export default meta
type Story = StoryObj

function Section({ id, index, title, description, children }: { id: string; index: number; title: string; description: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">Section {index}</Text>
        <Text id={id} as="h2" variant="title" leading="snug">
          {title}
        </Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Frame({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Text size="xs" weight="medium" tone="muted">
        {label}
      </Text>
      {children}
    </div>
  )
}

function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex max-w-7xl flex-col gap-12 p-6 lg:p-10">{children}</div>
}

function OverviewPage() {
  return (
    <Page>
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">Feature overview</Text>
        <Text as="h1" variant="display">
          Demos
        </Text>
        <Text size="sm" tone="soft" leading="relaxed">
          Public EU pilot-site page: portfolio KPIs, the site map, the filterable site grid and live site specifications. Spec loading, empty and
          error states are the stories below.
        </Text>
      </div>

      <Section id="demos-page" index={1} title="Demo sites page" description="The full marketing page: PageHeader KPIs, map + coverage, site grid and specs. Hover a card to light up its pin.">
        <Frame label="All sites">
          <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg)">
            <DemoSitesContent sites={demoSites} />
          </div>
        </Frame>
        <Frame label="A site without KPIs — portfolio KPIs only count sites with data">
          <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg)">
            <DemoSitesContent sites={[...demoSites, siteWithoutKpis]} />
          </div>
        </Frame>
      </Section>

      <Section id="demos-cards" index={2} title="Site card" description="Country accent, asset inventory with capacities and three KPIs.">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Frame label="Netherlands">
            <DemoSiteCard site={demoSites[0]} />
          </Frame>
          <Frame label="Sweden">
            <DemoSiteCard site={demoSites[2]} />
          </Frame>
          <Frame label="Belgium">
            <DemoSiteCard site={demoSites[3]} />
          </Frame>
          <Frame label="Without KPIs">
            <DemoSiteCard site={siteWithoutKpis} />
          </Frame>
        </div>
      </Section>

      <Section id="demos-map" index={3} title="Europe map" description="Pins coloured by country; the highlight is driven by a hovered card or the pin itself.">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Frame label="Default">
            <DemoEuropeMap sites={demoSites} />
          </Frame>
          <Frame label="Highlighted from outside">
            <DemoEuropeMap sites={demoSites} activeId={demoSites[0].id} />
          </Frame>
          <Frame label="Highlighted near the top edge — tooltip flips below">
            <DemoEuropeMap sites={demoSites} activeId={demoSites[2].id} />
          </Frame>
          <Frame label="No sites">
            <DemoEuropeMap sites={[]} />
          </Frame>
        </div>
      </Section>

      <Section id="demos-filter" index={4} title="Country filter" description="Single-select country chips with counts above the site grid. The Overview play filters to Sweden.">
        <Frame label="All sites">
          <DemoCountryFilter sites={demoSites} />
        </Frame>
        <Frame label="Empty">
          <DemoCountryFilter sites={[]} />
        </Frame>
      </Section>

      <Section id="demos-specs" index={5} title="Site specifications" description="Collapsible configuration card per pilot site from /demos/configs. The Overview play collapses the first card.">
        <DemoSiteSpecs />
      </Section>
    </Page>
  )
}

/** Every demos component and state that shares the default API. Play: filter to Sweden, collapse a spec card. */
export const Overview: Story = {
  render: () => <OverviewPage />,
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)

    await step('Filter the site grid to Sweden', async () => {
      const filter = within(canvas.getByRole('region', { name: 'Country filter' }))
      await userEvent.click(filter.getAllByRole('radio', { name: /sweden/i })[0])
      const swedish = demoSites.filter((s) => s.country === 'SE')
      await waitFor(() => expect(filter.getAllByRole('article')).toHaveLength(swedish.length))
    })

    await step('Collapse the first site spec card', async () => {
      const specs = within(canvas.getByRole('region', { name: 'Site specifications' }))
      const [toggle] = await specs.findAllByRole('button', { name: /hide .* details/i })
      await userEvent.click(toggle)
      await expect(toggle).toHaveAttribute('aria-expanded', 'false')
    })
  },
}

/** The same page in the light theme. */
export const OverviewLight: Story = {
  globals: { theme: 'light' },
  render: () => <OverviewPage />,
}

/** Specs still loading below the site grid. */
export const SpecsLoading: Story = {
  parameters: { apiPending: true },
  render: () => <DemoSitesContent sites={demoSites} />,
}

/** No sites and no specs: map, coverage, grid and specs all show their empty states. */
export const SpecsEmpty: Story = {
  parameters: { mockApi: { '/demos/configs': [] } },
  render: () => <DemoSitesContent sites={[]} />,
}

export const SpecsError: Story = {
  parameters: { mockApi: { '/demos/configs': { status: 500, body: { detail: 'Demo registry unavailable' } } } },
  render: () => (
    <Page>
      <DemoSiteSpecs />
    </Page>
  ),
}
