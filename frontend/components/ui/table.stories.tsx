import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Eye, Pencil, Trash2 } from '@/components/ui/solar-icons'
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
  TableCaption,
} from './table'
import { Badge } from './badge'
import { Button } from './button'
import { EmptyState } from './empty-state'
import { Text } from './text'

const meta: Meta<typeof Table> = {
  title: 'Components/Table',
  component: Table,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Table>

const energyAssets = [
  { id: 'AST-01', name: 'Rooftop Solar PV Array 1', type: 'Solar PV', output: 184.2, capacity: 250.0, tariff: 42.5, status: 'Operational', variant: 'success' as const },
  { id: 'AST-02', name: 'District Heat Pump North', type: 'Heat Pump', output: 45.0, capacity: 60.0, tariff: 58.2, status: 'Active', variant: 'brand' as const },
  { id: 'AST-03', name: 'BESS Battery Unit Alpha', type: 'Storage', output: -35.0, capacity: 500.0, tariff: 36.1, status: 'Charging', variant: 'info' as const },
  { id: 'AST-04', name: 'Biomass Peaker Boiler', type: 'Thermal', output: 0.0, capacity: 150.0, tariff: 82.0, status: 'Standby', variant: 'warning' as const },
]

export const Default: Story = {
  name: 'Standard with Numeric Columns',
  render: () => (
    <div className="max-w-4xl">
      <Table framed>
        <TableCaption>Active energy generation and storage assets across district microgrid.</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead>Asset ID</TableHead>
            <TableHead>Name</TableHead>
            <TableHead>Type</TableHead>
            <TableHead numeric>Output (kW)</TableHead>
            <TableHead numeric>Capacity (kWp / kWh)</TableHead>
            <TableHead numeric>Tariff (€/MWh)</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="w-0">
              <Text as="span" className="sr-only">Actions</Text>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {energyAssets.map((asset) => (
            <TableRow key={asset.id}>
              <TableCell className="text-numeric text-xs text-(--text-muted)">{asset.id}</TableCell>
              <TableCell className="font-medium text-(--text-default)">{asset.name}</TableCell>
              <TableCell className="text-(--text-soft)">{asset.type}</TableCell>
              <TableCell numeric>{asset.output.toFixed(1)}</TableCell>
              <TableCell numeric>{asset.capacity.toFixed(1)}</TableCell>
              <TableCell numeric>€{asset.tariff.toFixed(2)}</TableCell>
              <TableCell>
                <Badge variant={asset.variant}>{asset.status}</Badge>
              </TableCell>
              <TableCell className="py-2">
                <div className="flex justify-end gap-1">
                  <Button variant="ghost" size="icon" aria-label={`View ${asset.name}`}>
                    <Eye aria-hidden="true" />
                  </Button>
                  <Button variant="ghost" size="icon" aria-label={`Edit ${asset.name}`}>
                    <Pencil aria-hidden="true" />
                  </Button>
                  <Button variant="ghost" size="icon" aria-label={`Delete ${asset.name}`}>
                    <Trash2 aria-hidden="true" />
                  </Button>
                </div>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
        <TableFooter>
          <TableRow>
            <TableCell colSpan={3}>Total District Output</TableCell>
            <TableCell numeric>194.2 kW</TableCell>
            <TableCell numeric>960.0 kW / kWh</TableCell>
            <TableCell colSpan={3} />
          </TableRow>
        </TableFooter>
      </Table>
    </div>
  ),
}

export const SelectedRow: Story = {
  name: 'With Selected Row Highlight',
  render: () => (
    <div className="max-w-3xl">
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Asset</TableHead>
            <TableHead>Type</TableHead>
            <TableHead numeric>Output (kW)</TableHead>
            <TableHead>Status</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell className="font-medium">Solar Array East</TableCell>
            <TableCell>PV</TableCell>
            <TableCell numeric>142.5</TableCell>
            <TableCell><Badge variant="success">Online</Badge></TableCell>
          </TableRow>
          <TableRow data-state="selected">
            <TableCell className="font-medium">Central BESS Alpha (Selected)</TableCell>
            <TableCell>Storage</TableCell>
            <TableCell numeric>-50.0</TableCell>
            <TableCell><Badge variant="info">Charging</Badge></TableCell>
          </TableRow>
          <TableRow>
            <TableCell className="font-medium">Heat Pump South</TableCell>
            <TableCell>Thermal</TableCell>
            <TableCell numeric>88.0</TableCell>
            <TableCell><Badge variant="brand">Active</Badge></TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  ),
}

export const EmptyTable: Story = {
  name: 'Empty Table State',
  render: () => (
    <div className="max-w-3xl">
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Asset ID</TableHead>
            <TableHead>Name</TableHead>
            <TableHead numeric>Output (kW)</TableHead>
            <TableHead>Status</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell colSpan={4} className="h-44 p-4 text-center">
              <EmptyState
                title="No energy assets found"
                description="Connect telemetry nodes or create a simulation asset."
              />
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  ),
}
