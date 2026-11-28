import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, userEvent, within } from 'storybook/test'
import { DocumentPage } from './document-page'

/**
 * Docs: PageHeader, grouped "On this page" contents rail, and Guidance / Examples / References /
 * Compliance tabs. Compliance is the static EU AI Act reference (classification, article
 * requirements with search + status filter, documentation links, AI algorithms). Copy lives in
 * `content.ts`, no API.
 */
const meta: Meta<typeof DocumentPage> = {
  title: 'Features/Docs',
  component: DocumentPage,
  parameters: { layout: 'fullscreen' },
  decorators: [
    (Story) => (
      <div className="px-4 py-8 sm:px-6 lg:px-8">
        <Story />
      </div>
    ),
  ],
}

export default meta
type Story = StoryObj<typeof DocumentPage>

/** Guidance tab (default). */
export const Overview: Story = { globals: { theme: 'light' } }

export const OverviewDark: Story = { globals: { theme: 'dark' } }

/** The contents rail switches back to Guidance and scrolls to the section. */
export const JumpFromContents: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('tab', { name: /examples/i }))
    await userEvent.click(canvas.getByRole('link', { name: /enforcement rules/i }))
    await expect(canvas.getByRole('tab', { name: 'Guidance' })).toHaveAttribute('aria-selected', 'true')
    await expect(canvas.getByRole('heading', { name: 'Enforcement rules' })).toBeInTheDocument()
  },
}

/** Examples tab: Need / Use / Avoid conformance table. */
export const Examples: Story = {
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('tab', { name: /examples/i }))
  },
}

/** References tab: FAQ accordion. */
export const References: Story = {
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('tab', { name: /references/i }))
  },
}

/** Compliance tab, as opened by `/docs?tab=compliance` (the old `/compliance` URL redirects here). */
export const Compliance: Story = { args: { initialTab: 'compliance' }, globals: { theme: 'light' } }

export const ComplianceDark: Story = { args: { initialTab: 'compliance' }, globals: { theme: 'dark' } }

/** A rail link opens the Compliance tab; a search that matches no article shows the filtered empty state. */
export const NoMatchingRequirements: Story = {
  globals: { theme: 'light' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('link', { name: /article requirements/i }))
    await expect(canvas.getByRole('tab', { name: 'Compliance' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.type(canvas.getByRole('searchbox', { name: /search requirements/i }), 'article 72')
    await expect(await canvas.findByText('No matching requirements')).toBeInTheDocument()
  },
}

/** Mobile width: rail stacks above the content, compliance summary wraps to two columns. */
export const Narrow: Story = {
  args: { initialTab: 'compliance' },
  decorators: [(Story) => <div className="max-w-md"><Story /></div>],
}
