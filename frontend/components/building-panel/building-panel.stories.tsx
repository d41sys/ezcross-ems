import { useState, type ComponentProps, type ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { Card, Text } from '@/components/ui'
import type { BuildingInfoState } from '@/types/environment-metadata'
import { BuildingDetailDialog } from './building-detail-dialog'
import { BuildingInfoForm } from './building-info-form'
import { BuildingPreview, type BuildingPreviewProps } from './building-preview'
import {
  buildingDialogMockApi,
  buildingInfo,
  createBuildingMockApi,
  residentialAssets,
  residentialBlock,
} from './__fixtures__/building'

const siblings = [
  { id: 3, name: 'Residential block A' },
  { id: 4, name: 'Residential block B' },
  { id: 5, name: 'School De Regenboog' },
]

const emptyInfo: BuildingInfoState = {
  name: '',
  groupBuildingId: '',
  address: '',
  useThermalDemand: false,
  parameterFileName: '',
  weatherAddress: '',
  retrofitPackage: 'Basecase',
  retrofitParameters: '',
}

const PREVIEWS: { title: string; props: BuildingPreviewProps }[] = [
  { title: 'House · PV, battery, heat pump, EV', props: { buildingType: 'RESIDENTIAL', floors: 2, hasPV: true, hasBattery: true, hasHP: true, hasEV: true } },
  { title: 'House · grid only', props: { buildingType: 'RESIDENTIAL', floors: 2 } },
  { title: 'Apartment block · API assets with figures', props: { buildingType: 'RESIDENTIAL', floors: 5, assets: residentialAssets } },
  { title: 'Office tower · heat pump + EV', props: { buildingType: 'OFFICE', floors: 12, hasHP: true, hasEV: true } },
  { title: 'School · PV + boiler', props: { buildingType: 'SCHOOL', floors: 2, hasPV: true, hasBoiler: true } },
  { title: 'Warehouse · off-grid, PV + battery', props: { buildingType: 'WAREHOUSE', floors: 1, hasPV: true, hasBattery: true, gridConnected: false } },
]

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow" as="h2">{title}</Text>
        <Text size="sm" tone="muted">{description}</Text>
      </div>
      {children}
    </section>
  )
}

function ControlledForm({ initial }: { initial: BuildingInfoState }) {
  const [info, setInfo] = useState(initial)
  return (
    <Card className="p-6">
      <BuildingInfoForm
        buildingInfo={info}
        onChange={setInfo}
        buildings={siblings}
      />
    </Card>
  )
}

/** The dialog with its building info held in state, so every field and profile source is editable. */
function ControlledDialog(args: ComponentProps<typeof BuildingDetailDialog>) {
  const [info, setInfo] = useState(args.buildingInfo ?? buildingInfo)
  return (
    <BuildingDetailDialog
      {...args}
      buildingInfo={info}
      onBuildingInfoChange={(next) => {
        setInfo(next)
        args.onBuildingInfoChange?.(next)
      }}
    />
  )
}

const meta: Meta<typeof BuildingDetailDialog> = {
  title: 'Features/Building Panel',
  component: BuildingDetailDialog,
  parameters: { layout: 'fullscreen', mockApi: buildingDialogMockApi },
  render: (args) => <ControlledDialog {...args} />,
  args: {
    building: residentialBlock,
    token: 'storybook-token',
    onClose: fn(),
    onAssetsUpdated: fn(),
    buildingInfo,
    onBuildingInfoChange: fn(),
  },
}

export default meta
type Story = StoryObj<typeof BuildingDetailDialog>

export const Overview: Story = {
  render: () => (
    <div className="flex flex-col gap-10 p-8">
      <Section
        title="3D site preview"
        description="Kenney buildings (CC0) with procedural assets: PV on the roof, heat pump, battery and EV charger against the walls, a lattice pylon whose service drop runs to a bracket on the building. Hovering an asset or its chip tints that asset in its carrier colour and shows its card (it goes when the pointer leaves the pane); click to pin, click empty space or press Escape to unpin. Drag to orbit."
      >
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {PREVIEWS.map(({ title, props }) => (
            <div key={title} className="flex flex-col gap-2">
              <div className="flex h-96 overflow-hidden rounded-md bg-(--surface-subtle)">
                <BuildingPreview className="flex-1" listClassName="px-3 pb-3" {...props} />
              </div>
              <Text size="sm" tone="soft">{title}</Text>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Building info form" description="Identity (street & city + postal code), climate and envelope parameters as compact rows — filled and empty.">
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <ControlledForm initial={buildingInfo} />
          <ControlledForm initial={emptyInfo} />
        </div>
      </Section>
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    // The asset list mirrors the scene: clicking a chip pins that asset.
    const [firstList] = await canvas.findAllByRole('list', { name: /site energy assets/i })
    const pv = within(firstList).getByRole('button', { name: /^solar pv/i })
    await userEvent.click(pv)
    await expect(pv).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(pv)
    await expect(pv).toHaveAttribute('aria-pressed', 'false')
  },
}

/** Records the profile uploads the Dialog story makes (kind, uploaded file name). */
const profileUpload = fn()

/** The detail dialog: header row, then the edge-to-edge 3D pane and the Building section (form, envelope rows, profiles). */
export const Dialog: Story = {
  parameters: {
    mockApi: createBuildingMockApi(residentialAssets, { onProfileUpload: profileUpload }),
  },
  play: async () => {
    const body = within(document.body)
    const demand = await body.findByRole('group', { name: 'Demand profile' })
    // Experiments read uploaded full-year profiles: pick a workspace dataset or upload a CSV.
    await userEvent.click(within(demand).getByRole('radio', { name: 'Upload file' }))
    await expect(within(demand).getByRole('radio', { name: 'Upload file' })).toHaveAttribute('aria-checked', 'true')
    await userEvent.click(within(demand).getByRole('radio', { name: 'Dataset' }))
    await expect(within(demand).getByRole('radio', { name: 'Dataset' })).toBeChecked()
    await waitFor(() => expect(within(demand).getByRole('status')).toHaveTextContent('Stored 2025 profile · 8,760 h'))

    // Picking a dataset uploads its values as the building's demand profile.
    profileUpload.mockClear()
    await userEvent.click(within(demand).getByRole('combobox', { name: /demand profile dataset/i }))
    await userEvent.click(await body.findByRole('option', { name: /block a smart-meter load 2025/i }))
    await waitFor(() => expect(profileUpload).toHaveBeenCalledWith('demand', 'Block A smart-meter load 2025.csv'))
    await waitFor(() => expect(within(demand).getByRole('status')).toHaveTextContent('from Block A smart-meter load 2025'))

    // Retrofit parameters are one labelled field each.
    await expect(body.getByLabelText(/REXT/)).toHaveValue(3.5)
  },
}

/** Energy assets: PV with its profile source, compact BESS/HP rows (former BatteryTab play). */
export const DialogAssets: Story = {
  play: async () => {
    const body = within(document.body)
    await userEvent.click(await body.findByRole('tab', { name: /energy assets/i }))
    const editor = await body.findByRole('group', { name: 'Energy assets' })
    // PV opens first: generation profile source + sizing rows.
    await expect(await within(editor).findByRole('group', { name: 'PV generation profile' })).toBeVisible()
    await expect(within(editor).getByLabelText('Peak capacity')).toHaveValue(180)
    // The heat pump row reports its COP, never a percentage.
    await expect(within(editor).getByRole('button', { name: /^air-source heat pump/i })).toHaveTextContent('COP 3.5')
    await userEvent.click(within(editor).getByRole('button', { name: /^community bess/i }))
    await expect(await body.findByRole('button', { name: /remove battery/i })).toBeVisible()
    await expect(within(editor).getByLabelText('SoC min')).toHaveValue(10)
  },
}

/** Building without assets: add a battery from the menu, edit it, then remove it again (former AddAssetMenu play). */
export const DialogAddAsset: Story = {
  parameters: {
    mockApi: createBuildingMockApi([]),
  },
  play: async () => {
    const body = within(document.body)
    await userEvent.click(await body.findByRole('tab', { name: /energy assets/i }))
    await userEvent.click(await body.findByRole('button', { name: /add asset/i }))
    await userEvent.click(await body.findByRole('menuitem', { name: /battery/i }))

    // The new asset opens in the editor and joins the site list (and the 3D scene).
    const editor = await body.findByRole('group', { name: 'Energy assets' })
    await expect(within(editor).getByRole('button', { name: /^battery/i })).toBeInTheDocument()
    await expect(within(body.getByRole('list', { name: 'Site energy assets' })).getByRole('button', { name: /^battery/i })).toBeInTheDocument()
    // New assets start from their own figures (40 kWh for a battery).
    const storage = await within(editor).findByLabelText('Battery capacity')
    await expect(storage).toHaveValue(40)
    await userEvent.type(storage, '{backspace}5')
    await expect(storage).toHaveValue(45)
    await expect(body.getByRole('button', { name: /save changes/i })).toBeEnabled()

    await userEvent.click(body.getByRole('button', { name: /remove battery/i }))
    await expect(await body.findByText('No energy assets yet')).toBeInTheDocument()
    await waitFor(() =>
      expect(within(body.getByRole('list', { name: 'Site energy assets' })).queryByRole('button', { name: /^battery/i })).not.toBeInTheDocument()
    )
  },
}

const embeddedRuns: ComponentProps<typeof BuildingDetailDialog>['runs'] = [
  {
    id: 12,
    environment_id: residentialBlock.environment_id,
    status: 'COMPLETED',
    algorithm: 'MILP',
    selected_simulation_ids: [],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: null,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2026-03-02T10:00:00Z',
    updated_at: '2026-03-02T10:05:00Z',
  },
]

/** The inline inspector: identity, expandable asset rows, and runs below. */
export const Embedded: Story = {
  parameters: { layout: 'padded' },
  args: {
    embedded: true,
    runs: embeddedRuns,
    onOpenRun: fn(),
    onDirtyChange: fn(),
  },
  render: (args) => (
    <div className="flex h-[760px] w-[400px]">
      <ControlledDialog {...args} />
    </div>
  ),
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('heading', { name: residentialBlock.name })).toBeVisible()
    await userEvent.click(canvas.getByRole('button', { name: 'Edit building name' }))
    await expect(canvas.getByRole('textbox', { name: 'Building name' })).toHaveValue(residentialBlock.name)
    await userEvent.keyboard('{Escape}')
    await expect(canvas.queryByRole('combobox', { name: 'Building' })).not.toBeInTheDocument()
    await userEvent.click(await canvas.findByRole('button', { name: /^Rooftop PV/ }))
    await expect(canvas.getByRole('heading', { name: 'Equipment settings' })).toBeVisible()
    await expect(await canvas.findByRole('group', { name: 'PV generation profile' })).toBeVisible()
    await expect(canvas.getByRole('group', { name: 'Generation reference' })).toBeVisible()
    await userEvent.click(canvas.getByRole('button', { name: 'Open results of run R-12' }))
    await expect(args.onOpenRun).toHaveBeenCalled()
  },
}
