import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Form,
  FormItem,
  FormLabel,
  FormControl,
  FormDescription,
  FormSubmitButton,
  FormActions,
  FieldSet,
  FieldLegend,
  FieldGroup,
} from './form'
import { Text } from './text'
import { Input } from './input'
import { Button } from './button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './select'

const meta: Meta = {
  title: 'Components/Form',
  tags: ['autodocs'],
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj
export const AddBatteryAssetForm: Story = {
  render: () => (
    <div className="w-[640px]">
      <Form
        card
        layout="grid"
        onSubmit={async () => {
          const { promise, resolve } = Promise.withResolvers<void>()
          setTimeout(resolve, 1200)
          await promise
        }}
      >
        <div className="col-span-full border-b border-(--border-subtle) pb-3 mb-1">
          <Text as="h2" weight="semibold" tone="default" className="text-base">Add Battery Asset (BESS)</Text>
          <Text as="p" variant="caption">Configure storage capacity, power electronics, and market grid connection.</Text>
        </div>

        {/* Section 1: Asset Identity */}
        <div className="col-span-full">
          <FieldSet>
            <FieldLegend>Identification & Geography</FieldLegend>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <FormItem>
                <FormLabel htmlFor="bess-name">Asset Name</FormLabel>
                <FormControl>
                  <Input id="bess-name" defaultValue="Eindhoven North BESS-01" placeholder="e.g. Battery Unit 1" />
                </FormControl>
                <FormDescription>Human-readable identifier in workspace.</FormDescription>
              </FormItem>

              <FormItem>
                <FormLabel htmlFor="bess-slug">System Identifier (Slug)</FormLabel>
                <FormControl>
                  <Input id="bess-slug" defaultValue="nl-ehv-bess-01" placeholder="e.g. bldg-a-bat" />
                </FormControl>
                <FormDescription>Unique key in optimization engine.</FormDescription>
              </FormItem>
            </div>
          </FieldSet>
        </div>

        {/* Section 2: Storage Physics */}
        <div className="col-span-full">
          <FieldSet>
            <FieldLegend>Technical Sizing & Ratings</FieldLegend>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <FormItem>
                <FormLabel htmlFor="rated-power">Rated Power Output (kW)</FormLabel>
                <FormControl>
                  <Input
                    id="rated-power"
                    type="number"
                    stepper
                    unit="kW"
                    defaultValue={500}
                    min={10}
                    max={10000}
                    step={50}
                  />
                </FormControl>
                <FormDescription>Continuous bidirectional inverter capacity.</FormDescription>
              </FormItem>

              <FormItem>
                <FormLabel htmlFor="storage-capacity">Usable Storage Capacity (kWh)</FormLabel>
                <FormControl>
                  <Input
                    id="storage-capacity"
                    type="number"
                    stepper
                    unit="kWh"
                    defaultValue={1000}
                    min={20}
                    max={20000}
                    step={100}
                  />
                </FormControl>
                <FormDescription>Net nameplate storage capacity.</FormDescription>
              </FormItem>

              <FormItem>
                <FormLabel htmlFor="roundtrip-eff">Round-Trip Efficiency (%)</FormLabel>
                <FormControl>
                  <Input
                    id="roundtrip-eff"
                    type="number"
                    stepper
                    unit="%"
                    defaultValue={88}
                    min={50}
                    max={98}
                    step={1}
                  />
                </FormControl>
                <FormDescription>Combined AC-to-AC round-trip efficiency.</FormDescription>
              </FormItem>

              <FormItem>
                <FormLabel htmlFor="market-zone">Grid Interconnect Zone</FormLabel>
                <FormControl>
                  <Select defaultValue="nl-epex">
                    <SelectTrigger id="market-zone" aria-label="Grid interconnect zone">
                      <SelectValue placeholder="Select bidding zone…" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="nl-epex">Netherlands (EPEX NL)</SelectItem>
                      <SelectItem value="be-epex">Belgium (EPEX BE)</SelectItem>
                      <SelectItem value="se3-nordpool">Sweden SE3 (Nord Pool)</SelectItem>
                    </SelectContent>
                  </Select>
                </FormControl>
                <FormDescription>Settlement bidding area for day-ahead spot.</FormDescription>
              </FormItem>
            </div>
          </FieldSet>
        </div>

        {/* Footer Actions */}
        <FormActions align="right">
          <Button type="button" variant="ghost">
            Cancel
          </Button>
          <FormSubmitButton pendingChildren="Deploying battery asset…">
            Save Battery Asset
          </FormSubmitButton>
        </FormActions>
      </Form>
    </div>
  ),
}
