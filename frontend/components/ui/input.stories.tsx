import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Search, Euro, Zap, Copy } from '@/components/ui/solar-icons'
import {
  Input,
  Textarea,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupText,
  InputGroupInput,
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldSet,
  FieldLegend,
} from './input'
import { Kbd } from './kbd'
import { Text } from './text'

const meta: Meta<typeof Input> = {
  title: 'Primitives/Inputs/Input',
  component: Input,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Input>

export const Default: Story = {
  render: () => (
    <div className="w-80">
      <Input placeholder="e.g. rooftop-pv-building-a" aria-label="Asset slug" />
    </div>
  ),
}

export const PasswordReveal: Story = {
  render: () => (
    <div className="w-80">
      <Field>
        <FieldLabel htmlFor="scada-pass">SCADA Gateway Password</FieldLabel>
        <Input
          id="scada-pass"
          type="password"
          defaultValue="SolarGrid!2026"
          placeholder="Enter access token…"
        />
        <FieldDescription>Requires minimum 12 characters and uppercase letter.</FieldDescription>
      </Field>
    </div>
  ),
}

export const NumberWithStepper: Story = {
  render: () => (
    <div className="w-80 space-y-4">
      <Field>
        <FieldLabel htmlFor="bess-cap">Battery Inverter Active Power</FieldLabel>
        <Input
          id="bess-cap"
          type="number"
          stepper
          unit="kW"
          defaultValue={250}
          min={0}
          max={1000}
          step={25}
        />
        <FieldDescription>Adjustable in 25 kW increments.</FieldDescription>
      </Field>

      <Field>
        <FieldLabel htmlFor="tariff-rate">Day-Ahead Clearing Price</FieldLabel>
        <Input
          id="tariff-rate"
          type="number"
          stepper
          unit="€/MWh"
          defaultValue={145}
          min={-50}
          max={500}
          step={5}
        />
        <FieldDescription>EPEX SPOT NL settlement rate.</FieldDescription>
      </Field>
    </div>
  ),
}

export const Sizes: Story = {
  render: () => (
    <div className="w-80 space-y-3">
      <div>
        <Text variant="eyebrow" className="mb-1 block">Small (h-9)</Text>
        <Input inputSize="sm" defaultValue="125 kWp (East-West array)" />
      </div>
      <div>
        <Text variant="eyebrow" className="mb-1 block">Medium / Default (h-10)</Text>
        <Input inputSize="default" defaultValue="250 kWp (Standard)" />
      </div>
    </div>
  ),
}

export const InputGroupExamples: Story = {
  render: () => (
    <div className="w-80 space-y-4">
      <InputGroup>
        <InputGroupAddon align="inline-start">
          <InputGroupText>
            <Euro className="size-4" />
          </InputGroupText>
        </InputGroupAddon>
        <InputGroupInput placeholder="0.00" defaultValue="145.50" aria-label="Tariff price" />
        <InputGroupAddon align="inline-end">
          <InputGroupText>/MWh</InputGroupText>
        </InputGroupAddon>
      </InputGroup>

      <InputGroup>
        <InputGroupAddon align="inline-start">
          <InputGroupText>
            <Zap className="size-4 text-(--accent-text)" />
          </InputGroupText>
        </InputGroupAddon>
        <InputGroupInput placeholder="e.g. 250" defaultValue="250.0" aria-label="Max power output" />
        <InputGroupAddon align="inline-end">
          <InputGroupText>kW</InputGroupText>
        </InputGroupAddon>
      </InputGroup>

      <InputGroup>
        <InputGroupAddon align="inline-start">
          <InputGroupText>
            <Search className="size-4 text-(--text-muted)" />
          </InputGroupText>
        </InputGroupAddon>
        <InputGroupInput placeholder="Search energy assets…" aria-label="Search assets" />
        <InputGroupAddon align="inline-end">
          <Kbd>⌘K</Kbd>
        </InputGroupAddon>
      </InputGroup>

      <InputGroup>
        <InputGroupInput defaultValue="feed-token-nl-epex-2026" readOnly aria-label="Feed token" />
        <InputGroupAddon align="inline-end">
          <InputGroupButton size="xs" variant="ghost" aria-label="Copy token">
            <Copy className="size-3.5" />
            Copy
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>
    </div>
  ),
}

export const TextareaExample: Story = {
  render: () => (
    <div className="w-80">
      <Field>
        <FieldLabel htmlFor="scenario-desc">Scenario Assumptions</FieldLabel>
        <Textarea
          id="scenario-desc"
          rows={3}
          defaultValue="Peak shaving simulation assuming 85% round-trip battery efficiency and 15-minute resolution EPEX SPOT tariff feed."
        />
        <FieldDescription>Documented for audit trail in project report.</FieldDescription>
      </Field>
    </div>
  ),
}

export const WithError: Story = {
  render: () => (
    <div className="w-80">
      <Field data-invalid="true">
        <FieldLabel htmlFor="err-input">Feeder Capacity Rating</FieldLabel>
        <Input
          id="err-input"
          defaultValue="1200 kVA"
          aria-invalid="true"
        />
        <FieldError>
          Requested capacity exceeds main substation limit (630 kVA).
        </FieldError>
      </Field>
    </div>
  ),
}

/** Built-in field: `label`, `hint` and `error` props render the Field anatomy for you. */
export const WithLabelHintError: Story = {
  render: () => (
    <div className="flex w-80 flex-col gap-5">
      <Input label="Rooftop PV capacity" hint="Total rated DC capacity of all strings." defaultValue="350 kWp" />
      <Input label="Feeder export limit" error="Exceeds transformer head-room (500 kVA)." defaultValue="800 kVA" />
    </div>
  ),
}

export const HorizontalField: Story = {
  render: () => (
    <div className="w-96">
      <Field orientation="horizontal">
        <FieldLabel htmlFor="max-soc">Maximum state of charge</FieldLabel>
        <Input id="max-soc" defaultValue="90%" className="w-24 text-right" />
      </Field>
    </div>
  ),
}

export const FieldSetGroup: Story = {
  render: () => (
    <div className="w-80">
      <FieldSet>
        <FieldLegend>Storage parameters (NL-Zuid)</FieldLegend>
        <FieldGroup>
          <Input label="Battery energy capacity (kWh)" hint="Nominal usable storage." defaultValue="250" />
          <Input label="Continuous power rating (kW)" hint="Max charge/discharge power (0.5C)." defaultValue="125" />
        </FieldGroup>
      </FieldSet>
    </div>
  ),
}
