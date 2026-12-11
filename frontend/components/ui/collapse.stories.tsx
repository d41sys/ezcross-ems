import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useId, useState } from 'react'
import { ChevronRight } from '@/components/ui/solar-icons'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Collapse } from './collapse'
import { Input } from './input'
import { Stack } from './stack'
import { Switch } from './switch'
import { Text } from './text'

const meta: Meta<typeof Collapse> = {
  title: 'Primitives/Layout/Collapse',
  component: Collapse,
}
export default meta
type Story = StoryObj<typeof Collapse>

function SwitchReveal() {
  const [open, setOpen] = useState(false)
  return (
    <Stack gap={3} className="max-w-sm">
      <Switch label="Repeat on a schedule" checked={open} onCheckedChange={setOpen} />
      <Collapse open={open} innerClassName="pt-1">
        <Input label="Cadence (days)" type="number" defaultValue={7} />
      </Collapse>
    </Stack>
  )
}

/** A switch revealing extra fields: the height grows and shrinks like an accordion. */
export const SwitchRevealsFields: Story = {
  render: () => <SwitchReveal />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByRole('spinbutton', { name: /cadence/i })).toBeNull()
    await userEvent.click(canvas.getByRole('switch', { name: /repeat/i }))
    await expect(await canvas.findByRole('spinbutton', { name: /cadence/i })).toBeVisible()
  },
}

function Disclosure() {
  const [open, setOpen] = useState(false)
  const bodyId = useId()
  return (
    <div data-testid="log" className="h-40 max-w-sm overflow-y-auto rounded-lg border border-(--border-default) p-3">
      <Text as="p" variant="caption" tone="muted" className="h-28">
        Earlier output…
      </Text>
      <div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen((prev) => !prev)}
        >
          <ChevronRight aria-hidden="true" className={cn('transition-transform', open && 'rotate-90')} />
          Run log
        </Button>
        <Collapse open={open} id={bodyId} lazy scrollIntoViewOnOpen innerClassName="pt-1">
          <Text as="pre" mono size="xs" tone="soft" className="whitespace-pre">
            {'solver: MILP\ngap: 0.8 %\nstatus: optimal\nwall: 2.4 s'}
          </Text>
        </Collapse>
      </div>
    </div>
  )
}

/**
 * A disclosure row: `lazy` mounts the body on first open (it costs nothing while closed) and
 * `scrollIntoViewOnOpen` brings the row plus body into view once the height settles.
 */
export const LazyDisclosureScrollsIntoView: Story = {
  render: () => <Disclosure />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByText(/status: optimal/)).toBeNull()
    const log = canvas.getByTestId('log')
    const before = log.scrollTop
    await userEvent.click(canvas.getByRole('button', { name: /run log/i }))
    // A lazy body mounts at 0fr and expands a couple of frames later, so wait for the reveal.
    const body = await canvas.findByText(/status: optimal/)
    await waitFor(() => expect(body).toBeVisible())
    await waitFor(() => expect(log.scrollTop).toBeGreaterThan(before))
  },
}
