import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Accordion,
  AccordionItem,
  AccordionTrigger,
  AccordionContent,
} from './accordion'

const meta: Meta<typeof Accordion> = {
  title: 'Primitives/Display/Accordion',
  component: Accordion,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Accordion>

const ENERGY_FAQ = [
  {
    title: 'What objective function does the multi-asset optimiser minimise?',
    content:
      'Total net energy procurement costs, including day-ahead auction purchases, intraday balancing adjustments, grid peak penalties, and battery cycle degradation costs over a 24-hour rolling horizon.',
  },
  {
    title: 'How are EU AI Act high-risk requirements met in autonomous dispatch?',
    content:
      'Every automated decision is logged with SHAP feature importance vectors, bounded by hard physical asset constraints (COP curves, max C-rate), and subject to real-time human supervisor override buttons.',
  },
  {
    title: 'Which regional market services are supported for battery bidding?',
    content:
      'TenneT aFRR/GOPACS in the Netherlands, Svenska kraftnät FCR-N/FCR-D in Sweden (SE3/SE4), and Elia mFRR capacity in Belgium.',
  },
]

export const Bordered: Story = {
  name: 'Bordered (Default Card)',
  render: () => (
    <div className="max-w-2xl p-4">
      <Accordion items={ENERGY_FAQ} variant="bordered" />
    </div>
  ),
}

export const Separated: Story = {
  name: 'Separated (Individual Cards)',
  render: () => (
    <div className="max-w-2xl p-4">
      <Accordion items={ENERGY_FAQ} variant="separated" />
    </div>
  ),
}

export const Plain: Story = {
  name: 'Plain (No Border, No Radius)',
  render: () => (
    <div className="max-w-2xl p-4">
      <Accordion items={ENERGY_FAQ} variant="plain" />
    </div>
  ),
}

export const Composed: Story = {
  name: 'Composed with Compound Items',
  render: () => (
    <div className="max-w-2xl p-4">
      <Accordion type="single" collapsible variant="bordered">
        <AccordionItem value="item-1">
          <AccordionTrigger>Grid Interconnection Specs</AccordionTrigger>
          <AccordionContent>
            10 kV medium-voltage connection with 2.5 MVA transformer limit.
          </AccordionContent>
        </AccordionItem>
        <AccordionItem value="item-2">
          <AccordionTrigger>Emergency Islanding Sequence</AccordionTrigger>
          <AccordionContent>
            Automatic microgrid transition via fast static transfer switch within 16 ms.
          </AccordionContent>
        </AccordionItem>
      </Accordion>
    </div>
  ),
}
