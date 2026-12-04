import { useState } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { Plus } from '@/components/ui/solar-icons'
import { Button, Card, CardContent, Text } from '@/components/ui'
import { SchedulesClient } from './schedules-client'
import { ScheduleResultCard } from './schedule-result-card'
import { ScheduleCreateDialog } from './schedule-create-dialog'
import { TEMPLATE_PRESETS, TemplateJsonEditor, stringifyTemplate } from './template-json-editor'
import {
  createdScheduleRow,
  experimentApiRows,
  lastRunExperiment,
  schedules,
} from './__fixtures__/schedules'

/** Eight rows so the list footer paginates (6 per page), like the real workspace. */
const manySchedules = [
  ...schedules,
  ...schedules.map((s, i) => ({ ...s, id: 100 + i, name: `${s.name} · replica ${i + 1}` })),
  ...schedules.slice(0, 2).map((s, i) => ({ ...s, id: 200 + i, name: `${s.name} · archive ${i + 1}` })),
]

function TemplateEditorDemo({ initial }: { initial: string }) {
  const [value, setValue] = useState(initial)
  return <TemplateJsonEditor value={value} onChange={setValue} hint="Payload passed to the experiment runner." />
}

const meta: Meta = {
  title: 'Features/Schedules',
  parameters: {
    layout: 'fullscreen',
    mockApi: {
      '/api/v1/experiments': experimentApiRows,
      '/api/v1/schedules': createdScheduleRow,
    },
  },
}

export default meta
type Story = StoryObj

export const Overview: Story = {
  render: () => {
    const [createDialogOpen, setCreateDialogOpen] = useState(false)
    const [scheduleList, setScheduleList] = useState(manySchedules)

    const handleToggle = (target: (typeof schedules)[0]) => {
      setScheduleList((prev) =>
        prev.map((s) => (s.id === target.id ? { ...s, enabled: !s.enabled } : s)),
      )
    }

    const handleDelete = (target: (typeof schedules)[0]) => {
      setScheduleList((prev) => prev.filter((s) => s.id !== target.id))
    }

    return (
      <div className="mx-auto min-h-screen max-w-6xl space-y-12 bg-(--page-bg) p-6 lg:p-10">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <Text variant="eyebrow" tone="muted">
              Feature Overview
            </Text>
            <Text as="h1" variant="display" weight="bold">
              Automation Schedules
            </Text>
            <Text tone="soft" size="sm">
              Recurring automated experiment runs dispatched by Celery beat with interval/cron timing, metrics tracking, and run history.
            </Text>
          </div>

          <Button
            type="button"
            className="rounded-full"
            onClick={() => setCreateDialogOpen(true)}
          >
            <Plus className="mr-1.5 size-4" aria-hidden="true" />
            New Schedule Dialog
          </Button>
        </div>

        {/* Section 1: Full Schedules Client (Interactive List + Toolbar) */}
        <section className="space-y-4">
          <div>
            <Text variant="eyebrow" tone="muted">
              Section 1
            </Text>
            <Text as="h2" variant="title" weight="semibold">
              Schedules Client with Toolbar
            </Text>
            <Text size="xs" tone="muted">
              Search by name, filter by status (All, Active, Paused), sort, inline actions (toggle, delete, history) and the shared list footer (Showing x–y of n, 6 per page).
            </Text>
          </div>

          <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg) p-6">
            <SchedulesClient
              schedules={scheduleList}
              onToggle={handleToggle}
              onRequestDelete={handleDelete}
            />
          </div>
        </section>

        {/* Section 2: Schedule Result Card States */}
        <section className="space-y-4">
          <div>
            <Text variant="eyebrow" tone="muted">
              Section 2
            </Text>
            <Text as="h2" variant="title" weight="semibold">
              Schedule Result Card States
            </Text>
            <Text size="xs" tone="muted">
              Displaying key lifecycle states side-by-side with status Badges, metrics, and compact Timeline run history.
            </Text>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            {/* Completed with Metrics */}
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                1. Completed with Metrics &amp; Run History
              </Text>
              <ScheduleResultCard
                schedule={schedules[0]}
                lastRun={lastRunExperiment}
                onToggle={fn()}
                onRequestDelete={fn()}
              />
            </div>

            {/* Running State */}
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                2. Running in Progress
              </Text>
              <ScheduleResultCard
                schedule={schedules[1]}
                lastRun={{
                  ...lastRunExperiment,
                  id: 820,
                  status: 'running',
                  results: null,
                  durationSec: null,
                }}
                onToggle={fn()}
                onRequestDelete={fn()}
              />
            </div>

            {/* Failed State */}
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                3. Failed Execution
              </Text>
              <ScheduleResultCard
                schedule={{ ...schedules[0], id: 99, name: 'Peak shaving dispatch' }}
                lastRun={{
                  ...lastRunExperiment,
                  id: 821,
                  status: 'failed',
                  results: null,
                  errorMessage: 'ENTSO-E day-ahead feed timed out after 30s',
                }}
                onToggle={fn()}
                onRequestDelete={fn()}
              />
            </div>

            {/* Paused State */}
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                4. Paused Schedule
              </Text>
              <ScheduleResultCard
                schedule={schedules[2]}
                lastRun={null}
                onToggle={fn()}
                onRequestDelete={fn()}
              />
            </div>
          </div>
        </section>

        {/* Section 3: Template JSON editor */}
        <section className="space-y-4">
          <div>
            <Text variant="eyebrow" tone="muted">
              Section 3
            </Text>
            <Text as="h2" variant="title" weight="semibold">
              Template JSON editor
            </Text>
            <Text size="xs" tone="muted">
              Line-number gutter, monospace, live validation with line/column, per-service presets (Insert template) and Format.
            </Text>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                Valid · optimisation preset
              </Text>
              <TemplateEditorDemo initial={stringifyTemplate(TEMPLATE_PRESETS[1].config)} />
            </div>
            <div className="space-y-2">
              <Text size="xs" weight="medium" tone="muted">
                Invalid · trailing comma
              </Text>
              <TemplateEditorDemo initial={'{\n  "service": "forecasting",\n  "engine_id": "innova",\n}'} />
            </div>
          </div>
        </section>

        {/* Section 4: Empty State */}
        <section className="space-y-4">
          <div>
            <Text variant="eyebrow" tone="muted">
              Section 4
            </Text>
            <Text as="h2" variant="title" weight="semibold">
              Empty State
            </Text>
            <Text size="xs" tone="muted">
              Rendered when no schedules exist in the workspace.
            </Text>
          </div>

          <Card>
            <CardContent className="p-6">
              <SchedulesClient
                schedules={[]}
                onToggle={fn()}
                onRequestDelete={fn()}
              />
            </CardContent>
          </Card>
        </section>

        {/* Interactive Create Dialog */}
        <ScheduleCreateDialog
          open={createDialogOpen}
          token="storybook-token"
          onClose={() => setCreateDialogOpen(false)}
          onCreated={(created) => {
            setScheduleList((prev) => [created, ...prev])
            setCreateDialogOpen(false)
          }}
        />
      </div>
    )
  },
}

/** Create dialog open (cannot coexist with the page overview). */
export const CreateDialog: Story = {
  render: () => (
    <ScheduleCreateDialog open token="storybook-token" onClose={fn()} onCreated={fn()} />
  ),
}

/** Cron mode: the expression is described in plain words under the field. */
export const CreateDialogCron: Story = {
  render: () => (
    <ScheduleCreateDialog open token="storybook-token" onClose={fn()} onCreated={fn()} />
  ),
  play: async ({ canvasElement }) => {
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(await body.findByRole('radio', { name: 'Cron' }))
    const cron = await body.findByLabelText(/cron expression/i)
    await userEvent.type(cron, '0 6 * * 1-5')
    await expect(cron).toHaveValue('0 6 * * 1-5')
  },
}

/** Server rejects the schedule: the error shows inside the dialog and it stays open. */
export const CreateDialogServerError: Story = {
  render: () => (
    <ScheduleCreateDialog open token="storybook-token" onClose={fn()} onCreated={fn()} />
  ),
  parameters: {
    mockApi: { '/api/v1/schedules': { status: 422, body: { detail: 'interval_seconds must be ≥ 60' } } },
  },
  play: async ({ canvasElement }) => {
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.type(await body.findByLabelText(/^name$/i), 'Gent-Zuid PV forecast')
    await userEvent.click(await body.findByRole('button', { name: /create schedule/i }))
    const dialog = within(await body.findByRole('dialog'))
    await expect(await dialog.findByRole('alert')).toBeInTheDocument()
  },
}

/** Template JSON: insert a service preset, break the JSON (line/column error), then fix and format it. */
export const CreateDialogTemplate: Story = {
  render: () => (
    <ScheduleCreateDialog open token="storybook-token" onClose={fn()} onCreated={fn()} />
  ),
  play: async ({ canvasElement }) => {
    const body = within(canvasElement.ownerDocument.body)
    const editor = await body.findByLabelText('Template JSON')

    await userEvent.click(await body.findByRole('button', { name: 'Insert template' }))
    await userEvent.click(await body.findByRole('menuitem', { name: /optimisation/i }))
    await expect((editor as HTMLTextAreaElement).value).toContain('"service": "optimisation"')
    await expect(await body.findByText(/service: optimisation/)).toBeInTheDocument()

    await userEvent.clear(editor)
    await userEvent.type(editor, '{{"service": "forecasting",}')
    await expect(await body.findByText(/^Line 1, column/)).toBeInTheDocument()
    await expect(body.getByRole('button', { name: 'Format' })).toBeDisabled()

    await userEvent.clear(editor)
    await userEvent.type(editor, '{{"service":"forecasting"}')
    await userEvent.click(body.getByRole('button', { name: 'Format' }))
    await expect((editor as HTMLTextAreaElement).value).toBe('{\n  "service": "forecasting"\n}')
  },
}
