import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, within } from 'storybook/test'
import { MarketingLanding } from './marketing-landing'

const meta: Meta<typeof MarketingLanding> = {
  title: 'Features/Marketing',
  component: MarketingLanding,
  parameters: {
    layout: 'fullscreen',
    nextjs: { appDirectory: true, navigation: { pathname: '/' } },
  },
}

export default meta
type Story = StoryObj<typeof MarketingLanding>

/**
 * Full landing page: hero, workflow stage index, feature grid, market table, CTA.
 * Play: hero + closing CTAs route to register/demos; every stage-index link targets a section on the page.
 */
export const Overview: Story = {
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)

    await step('CTA links', async () => {
      const launch = canvas.getAllByRole('link', { name: /launch dashboard/i })
      const demos = canvas.getAllByRole('link', { name: /see demo sites/i })
      await expect(launch).toHaveLength(2)
      await expect(demos).toHaveLength(2)
      for (const link of launch) await expect(link).toHaveAttribute('href', '/auth/register')
      for (const link of demos) await expect(link).toHaveAttribute('href', '/demos')
    })

    await step('Stage index anchors resolve to sections', async () => {
      const stages = within(canvas.getByRole('navigation', { name: 'Platform workflow stages' })).getAllByRole('link')
      await expect(stages.length).toBeGreaterThan(0)
      for (const link of stages) {
        const id = link.getAttribute('href')?.replace(/^#/, '') ?? ''
        await expect(canvasElement.querySelector(`section[id="${id}"]`)).not.toBeNull()
      }
    })
  },
}

/** Same page at a 375px phone viewport so the responsive breakpoints actually collapse. */
export const Mobile: Story = {
  globals: { viewport: { value: 'mobile2', isRotated: false } },
}
