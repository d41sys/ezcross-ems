import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { UploadCloud } from 'lucide-react'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { LibraryClient } from './library-client'
import { DatasetsTab } from './datasets-tab'
import { ReferencesTab } from './references-tab'
import { SimulationsTab } from './simulations-tab'
import { DatasetTable } from '@/components/datasets/dataset-table'
import { SimulationsTable } from '@/components/simulations/simulations-table'
import {
  emptyLibraryMockApi,
  libraryMockApi,
  WORKSPACE_ID,
} from './__fixtures__/library'
import { Button, Card, CardContent, CardHeader, CardTitle, Text } from '@/components/ui'

function withWorkspace(id: number | null) {
  return () => {
    const prev = useWorkspaceStore.getState().activeWorkspaceId
    useWorkspaceStore.setState({ activeWorkspaceId: id })
    return () => {
      useWorkspaceStore.setState({ activeWorkspaceId: prev })
    }
  }
}

const meta: Meta<typeof LibraryClient> = {
  title: 'Features/Library',
  component: LibraryClient,
  args: { token: 'storybook-token' },
  parameters: {
    layout: 'fullscreen',
    mockApi: libraryMockApi,
  },
  beforeEach: withWorkspace(WORKSPACE_ID),
}

export default meta
type Story = StoryObj<typeof LibraryClient>

export const Overview: Story = {
  render: () => (
    <div className="min-h-screen bg-(--surface-canvas) p-6 md:p-10 space-y-12 max-w-7xl mx-auto">
      <div>
        <Text variant="eyebrow" tone="brand">
          Features / Library
        </Text>
        <Text as="h1" variant="display" className="mt-2">
          Workspace Knowledge & Asset Library
        </Text>
        <Text tone="soft" className="mt-2 max-w-[70ch]">
          Unified workspace repository managing simulation history, time-series datasets (CSV/Excel/JSON),
          and reference publications, reports, and links with shared table/grid views and pagination.
        </Text>
      </div>

      {/* ── 01. Complete Library Client Shell ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">01 / Library Client View</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Full tabbed workspace interface with active tab state and responsive navigation.
          </Text>
        </div>
        <Card className="p-6">
          <LibraryClient token="storybook-token" />
        </Card>
      </section>

      {/* ── 02. Datasets Feature Tab ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">02 / Datasets Tab (Batch-1 Integration)</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Integrated DatasetTable with category filtering, column search, sort order, and file actions.
          </Text>
        </div>
        <Card className="p-6">
          <DatasetsTab token="storybook-token" workspaceId={WORKSPACE_ID} />
        </Card>
      </section>

      {/* ── 03. References Knowledge Base ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">03 / References Tab</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Literature, standards, and reports with type badges, author metadata, external links, and grid/table toggle.
          </Text>
        </div>
        <Card className="p-6">
          <ReferencesTab token="storybook-token" workspaceId={WORKSPACE_ID} />
        </Card>
      </section>

      {/* ── 04. Workspace Simulations Tab ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">04 / Simulations Tab</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Shared SimulationsTable component with status badges, run duration, and visualization deep-links.
          </Text>
        </div>
        <Card className="p-6">
          <SimulationsTab token="storybook-token" workspaceId={WORKSPACE_ID} />
        </Card>
      </section>

      {/* ── 05. Edge States ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">05 / Empty States</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Empty tabs keep their primary action; the no-workspace banner is the “No Workspace Selected” story.
          </Text>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">Empty Datasets</CardTitle>
            </CardHeader>
            <CardContent>
              <DatasetTable
                datasets={[]}
                onEdit={fn()}
                onDelete={fn()}
                action={
                  <Button size="sm">
                    <UploadCloud data-icon="inline-start" aria-hidden="true" />
                    Upload Dataset
                  </Button>
                }
              />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">Empty Simulations</CardTitle>
            </CardHeader>
            <CardContent>
              <SimulationsTable
                simulations={[]}
                emptyTitle="No simulations found"
                emptyDescription="Completed simulation runs will appear here once they are associated with this workspace."
              />
            </CardContent>
          </Card>
        </div>
      </section>
    </div>
  ),
}

export const NoWorkspace: Story = {
  name: 'No Workspace Selected',
  beforeEach: withWorkspace(null),
  render: () => (
    <div className="p-8 max-w-4xl mx-auto">
      <LibraryClient token="storybook-token" />
    </div>
  ),
}

/** Every tab puts its primary action in the toolbar row, right of the view toggle. */
async function expectToolbarAction(canvasElement: HTMLElement, toolbar: RegExp, action: RegExp) {
  const group = await within(canvasElement).findByRole('group', { name: toolbar })
  await expect(within(group).getByRole('button', { name: action })).toBeVisible()
}

const shell: Story['render'] = (args) => (
  <div className="p-8 max-w-6xl mx-auto">
    <LibraryClient {...args} />
  </div>
)

export const DatasetsTabSwitch: Story = {
  name: 'Switch to Datasets',
  render: shell,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('tab', { name: /datasets/i }))
    await expectToolbarAction(canvasElement, /dataset filters/i, /upload dataset/i)
  },
}

export const ReferencesTabSwitch: Story = {
  name: 'Switch to References',
  render: shell,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('tab', { name: /references/i }))
    await expectToolbarAction(canvasElement, /reference filters/i, /add reference/i)
  },
}

export const UploadDataset: Story = {
  name: 'Datasets: Upload Dialog',
  render: () => (
    <div className="p-8 max-w-6xl mx-auto">
      <DatasetsTab token="storybook-token" workspaceId={WORKSPACE_ID} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const button = await within(canvasElement).findByRole('button', { name: /upload dataset/i })
    await userEvent.click(button)
    const body = within(canvasElement.ownerDocument.body)
    const dialog = await body.findByRole('dialog', { name: /upload dataset/i })
    await waitFor(() => expect(dialog).toBeVisible())
  },
}

export const PreviewDataset: Story = {
  name: 'Datasets: Preview Expanded',
  render: () => (
    <div className="p-8 max-w-6xl mx-auto">
      <DatasetsTab token="storybook-token" workspaceId={WORKSPACE_ID} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const [preview] = await within(canvasElement).findAllByRole('button', { name: /^preview /i })
    await userEvent.click(preview)
    const body = within(canvasElement.ownerDocument.body)
    await waitFor(() => expect(body.getByRole('dialog')).toBeVisible())
  },
}

export const AddReference: Story = {
  name: 'References: Add Dialog',
  render: () => (
    <div className="p-8 max-w-6xl mx-auto">
      <ReferencesTab token="storybook-token" workspaceId={WORKSPACE_ID} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    await expectToolbarAction(canvasElement, /reference filters/i, /add reference/i)
    const group = within(canvasElement).getByRole('group', { name: /reference filters/i })
    await userEvent.click(within(group).getByRole('button', { name: /add reference/i }))
    const body = within(canvasElement.ownerDocument.body)
    const dialog = await body.findByRole('dialog', { name: /add reference/i })
    await waitFor(() => expect(dialog).toBeVisible())
  },
}

export const EmptyWorkspace: Story = {
  name: 'Empty Workspace',
  render: shell,
  parameters: { mockApi: emptyLibraryMockApi },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText(/no simulations found/i)).toBeVisible()
    await userEvent.click(canvas.getByRole('tab', { name: /datasets/i }))
    await expect(await canvas.findByRole('button', { name: /upload dataset/i })).toBeVisible()
  },
}
