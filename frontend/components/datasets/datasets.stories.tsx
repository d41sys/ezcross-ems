import { useState, type ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { UploadCloud } from '@/components/ui/solar-icons'
import { Button, Card, PageHeader, Text } from '@/components/ui'
import { DatasetsClient } from './datasets-client'
import { DatasetTable } from './dataset-table'
import { DatasetGridEditor } from './dataset-grid-editor'
import { DatasetUploadDialog } from './dataset-upload-dialog'
import { datasets, preview } from './__fixtures__/datasets'

const uploadAction = (
  <Button size="sm">
    <UploadCloud data-icon="inline-start" aria-hidden="true" />
    Upload Dataset
  </Button>
)

const clientCallbacks = { onRefresh: fn(), onRequestDelete: fn(), uploadOpen: false, onUploadOpenChange: fn() }
const tableCallbacks = { onEdit: fn(), onDelete: fn(), onDownload: fn() }

/** Long name / description / date range: the card view must truncate and clamp, never overflow. */
const longDataset = {
  ...datasets[0],
  id: 9001,
  name: 'leidsche_rijn_district_heating_substation_hourly_demand_2019_2025_cleaned_v3.csv',
  description:
    'Hourly district-heating substation demand with outdoor temperature, solar irradiance, occupancy proxies and calendar covariates, resampled from 15-minute SCADA exports.',
}

/** Mirrors `datasets-panel.tsx`: the header owns the Upload action. */
function DatasetsPageDemo() {
  const [uploadOpen, setUploadOpen] = useState(false)
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Datasets"
        actions={
          <Button type="button" size="sm" shape="pill" onClick={() => setUploadOpen(true)}>
            <UploadCloud aria-hidden="true" data-icon="inline-start" />
            Upload dataset
          </Button>
        }
      />
      <DatasetsClient
        datasets={[longDataset, ...datasets]}
        loading={false}
        error={null}
        onRefresh={fn()}
        onRequestDelete={fn()}
        uploadOpen={uploadOpen}
        onUploadOpenChange={setUploadOpen}
      />
    </div>
  )
}

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">{title}</Text>
        <Text size="sm" tone="soft">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Tile({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Text variant="eyebrow" tone="muted">
        {label}
      </Text>
      {children}
    </div>
  )
}

function OverviewPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-12 p-6 md:p-10">
      <div className="flex flex-col gap-2">
        <Text variant="eyebrow" tone="brand">
          Features / Datasets
        </Text>
        <Text as="h1" variant="display">
          Time-series datasets
        </Text>
        <Text tone="soft" className="max-w-[70ch]">
          Upload, browse and preview CSV time series (demand, PV, weather, tariffs). The table, upload dialog
          and grid editor are also reused by the workspace Library.
        </Text>
      </div>

      <Section
        title="01 / Datasets page"
        description="Page header with the Upload action, KPI summary, then the records toolbar and table directly on the page (no wrapping card). The view toggle switches table ↔ cards; previewing a row opens the grid editor."
      >
        <DatasetsPageDemo />
      </Section>

      <Section title="02 / Page states" description="Loading skeletons, load error and the empty first-run state.">
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <Tile label="Loading">
            <DatasetsClient datasets={[]} loading error={null} {...clientCallbacks} />
          </Tile>
          <Tile label="Load error">
            <DatasetsClient
              datasets={[]}
              loading={false}
              error="Failed to load datasets. Check your connection and retry."
              {...clientCallbacks}
            />
          </Tile>
          <Tile label="Empty">
            <DatasetsClient datasets={[]} loading={false} error={null} {...clientCallbacks} />
          </Tile>
        </div>
      </Section>

      <Section
        title="03 / DatasetTable"
        description="Search, category filter, sort and table/card toggle; paginated at 8 per page (see 01). An optional primary action sits right of the view toggle and in the empty state (used by the workspace Library)."
      >
        <Tile label="Single page, with action">
          <DatasetTable datasets={[longDataset, ...datasets.slice(0, 3)]} action={uploadAction} {...tableCallbacks} />
        </Tile>
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          <Tile label="Empty">
            <Card className="p-5">
              <DatasetTable datasets={[]} {...tableCallbacks} />
            </Card>
          </Tile>
          <Tile label="Empty, with action">
            <Card className="p-5">
              <DatasetTable datasets={[]} action={uploadAction} {...tableCallbacks} />
            </Card>
          </Tile>
        </div>
      </Section>
    </div>
  )
}

const meta: Meta = {
  title: 'Features/Datasets',
  parameters: {
    layout: 'fullscreen',
    mockApi: { '/preview': preview, '/datasets': datasets[0] },
  },
}

export default meta
type Story = StoryObj

export const Overview: Story = {
  render: () => <OverviewPage />,
}

/** The view toggle: the rows icon shows the table, the grid icon shows cards (long content truncates / clamps). */
export const CardView: Story = {
  render: () => (
    <div className="mx-auto max-w-5xl p-6 md:p-10">
      <DatasetTable datasets={[longDataset, ...datasets]} {...tableCallbacks} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('table')).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('radio', { name: 'Card view' }))
    await expect(canvas.queryByRole('table')).not.toBeInTheDocument()
    const cards = canvas.getByLabelText('Dataset cards')
    await expect(within(cards).getByTitle(longDataset.name)).toBeInTheDocument()
    await expect(canvas.getByRole('radio', { name: 'Card view' })).toHaveAttribute('data-state', 'on')
  },
}

/* ── Grid editor (centred dialog) ── */

const editor = () => (
  <DatasetGridEditor dataset={datasets[0]} token="storybook-token" onClose={fn()} onSaved={fn()} />
)

/** Details form (name, category, description), read-only file facts and the first 100 rows. */
export const EditorPreview: Story = {
  parameters: { mockApi: { '/datasets/11/preview': preview } },
  render: editor,
}

/** Editing a field enables "Save changes"; saving confirms in the footer. */
export const EditorEdited: Story = {
  parameters: { mockApi: { '/datasets/11/preview': preview } },
  render: editor,
  play: async () => {
    const body = within(document.body)
    const save = await body.findByRole('button', { name: 'Save changes' })
    await expect(save).toBeDisabled()
    await userEvent.type(body.getByLabelText('Dataset description'), ' (validated)')
    await expect(save).toBeEnabled()
    await userEvent.click(save)
    await expect(await body.findByRole('status')).toHaveTextContent('Metadata updated successfully.')
  },
}

/** An empty name blocks the save with an inline field error. */
export const EditorNameRequired: Story = {
  parameters: { mockApi: { '/datasets/11/preview': preview } },
  render: editor,
  play: async () => {
    const body = within(document.body)
    await userEvent.clear(await body.findByLabelText('Dataset name'))
    await userEvent.click(body.getByRole('button', { name: 'Save changes' }))
    await expect(await body.findByText('Name is required')).toBeInTheDocument()
  },
}

/** Workspace Library mode: no update endpoint, so only the file facts and the preview. */
export const EditorReadOnly: Story = {
  parameters: { mockApi: { '/datasets/11/preview': preview } },
  render: () => (
    <DatasetGridEditor dataset={datasets[0]} token="storybook-token" onClose={fn()} readOnly />
  ),
}

export const EditorEmptyFile: Story = {
  parameters: { mockApi: { '/datasets/11/preview': { ...preview, columns: [], rows: [], total_rows: 0 } } },
  render: editor,
}

export const EditorLoading: Story = {
  beforeEach: () => {
    const previous = globalThis.fetch
    globalThis.fetch = (() => new Promise<Response>(() => {})) as unknown as typeof fetch
    return () => {
      globalThis.fetch = previous
    }
  },
  render: editor,
}

export const EditorLoadError: Story = {
  parameters: { mockApi: { '/datasets/11/preview': { status: 500, body: { detail: 'boom' } } } },
  render: editor,
}

/* ── Upload dialog ── */

const upload = () => (
  <DatasetUploadDialog open token="storybook-token" onClose={fn()} onUploaded={fn()} />
)

export const UploadEmpty: Story = {
  parameters: { mockApi: { '/datasets': datasets[0] } },
  render: upload,
}

/** A dropped CSV fills the name and guesses the category from the file name. */
export const UploadFileSelected: Story = {
  parameters: { mockApi: { '/datasets': datasets[0] } },
  render: upload,
  play: async () => {
    const body = within(document.body)
    const file = new File(
      ['timestamp,load_kw\n2024-01-01 00:00,142.1\n'],
      'amsterdam-noord-load-2024.csv',
      { type: 'text/csv' },
    )
    const input = await body.findByLabelText('Upload CSV file')
    await userEvent.upload(input, file)
  },
}
