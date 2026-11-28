import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, userEvent, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { MOCK_PENDING } from '../../.storybook/harness'
import { TariffChart } from './tariff-chart'
import { beTimeOfUsePreview, nlDynamicPreview, sessionFixture } from './__fixtures__/tariffs'

const emptyPreview = { ...nlDynamicPreview, country: 'DK', hours: [], import_prices: [], peak_hours: [], shoulder_hours: [], offpeak_hours: [] }

const meta = {
  title: 'Features/Finance',
  component: TariffChart,
  parameters: {
    layout: 'fullscreen',
    mockApi: {
      '/api/auth/session': sessionFixture,
      '/tariffs/NL/preview': nlDynamicPreview,
      '/tariffs/BE/preview': beTimeOfUsePreview,
      '/tariffs/DK/preview': emptyPreview,
      '/tariffs/DE/preview': MOCK_PENDING,
      '/tariffs/SE/preview': { status: 404, body: { detail: 'No tariff configured for SE' } },
    },
  },
} satisfies Meta<typeof TariffChart>

export default meta
type Story = StoryObj<typeof meta>

const SECTIONS = [
  { eyebrow: 'Dynamic day-ahead · NL', description: 'Hourly step curve: midday solar dip, evening peak.', country: 'NL' },
  { eyebrow: 'Time-of-use · BE', description: 'Band view: mean import price per off-peak, shoulder and peak band.', country: 'BE', defaultView: 'bands' },
  { eyebrow: 'Loading', description: 'Chart-sized skeleton while the preview request is open.', country: 'DE' },
  { eyebrow: 'Empty', description: 'The country returns no hourly prices.', country: 'DK' },
  { eyebrow: 'Error', description: 'The tariff lookup fails (HTTP 404).', country: 'SE' },
] as const

/** Play: the NL chart switches Hourly → Bands → Hourly through the Tariff view toggle. */
export const Overview: Story = {
  args: { country: 'NL' },
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)
    const nl = within(canvas.getByText(SECTIONS[0].eyebrow).closest('section') as HTMLElement)
    await nl.findByRole('figure', { name: 'NL tariff price preview' })
    const hourly = nl.getByRole('radio', { name: 'Hourly' })
    const bands = nl.getByRole('radio', { name: 'Bands' })
    await expect(hourly).toHaveAttribute('aria-checked', 'true')

    await step('Switch to time-of-use bands', async () => {
      await userEvent.click(bands)
      await expect(bands).toHaveAttribute('aria-checked', 'true')
      await expect(hourly).toHaveAttribute('aria-checked', 'false')
      await expect(nl.getByRole('figure', { name: 'NL tariff price preview' })).toBeVisible()
    })

    await step('Back to the hourly curve', async () => {
      await userEvent.click(hourly)
      await expect(hourly).toHaveAttribute('aria-checked', 'true')
    })
  },
  render: () => (
    <div className="flex min-h-screen flex-col gap-8 p-6 md:p-10">
      <div className="flex max-w-[65ch] flex-col gap-1.5">
        <Text variant="eyebrow">Features · Finance</Text>
        <Text as="h1" variant="title">Tariff preview</Text>
        <Text tone="soft" leading="relaxed">
          TariffChart: 24 h import/export prices per country from <Text as="span" mono>/tariffs/:country/preview</Text>,
          switchable between the hourly curve and time-of-use bands.
        </Text>
      </div>
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
        {SECTIONS.map((s) => (
          <section key={s.eyebrow} className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-col gap-1">
              <Text variant="eyebrow">{s.eyebrow}</Text>
              <Text size="sm" tone="soft">{s.description}</Text>
            </div>
            <TariffChart country={s.country} defaultView={'defaultView' in s ? s.defaultView : undefined} />
          </section>
        ))}
      </div>
    </div>
  ),
}
