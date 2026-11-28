import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Carousel,
  CarouselContent,
  CarouselItem,
  CarouselNext,
  CarouselPrevious,
} from './carousel'
import { Card, CardContent, CardHeader, CardTitle, CardDescription, CardEyebrow } from './card'
import { Badge } from './badge'
import { Text } from './text'

const meta: Meta<typeof Carousel> = {
  title: 'Components/Carousel',
  component: Carousel,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Carousel>

const scenarioCards = [
  { id: 1, title: 'Base Scenario: Direct Heat Only', capacity: '120 kWth', carbon: '84 t CO2e', cost: '€42,000 / yr', status: 'Baseline' },
  { id: 2, title: 'Scenario A: + Central BESS 500kWh', capacity: '500 kWh', carbon: '48 t CO2e', cost: '€31,200 / yr', status: 'Optimized' },
  { id: 3, title: 'Scenario B: + 250 kWp Rooftop PV', capacity: '250 kWp', carbon: '22 t CO2e', cost: '€24,800 / yr', status: 'Recommended' },
  { id: 4, title: 'Scenario C: Full Microgrid Islanding', capacity: '1.2 MWh', carbon: '12 t CO2e', cost: '€19,500 / yr', status: 'Self-Sufficient' },
]

export const Default: Story = {
  name: 'Asset Scenario Carousel',
  render: () => (
    <div className="mx-auto max-w-xl px-12 py-6">
      <Carousel opts={{ align: 'start' }}>
        <CarouselContent>
          {scenarioCards.map((card) => (
            <CarouselItem key={card.id} className="md:basis-1/2">
              <div className="p-1">
                <Card className="h-full">
                  <CardHeader>
                    <div className="flex items-center justify-between">
                      <CardEyebrow>OPT-{card.id}</CardEyebrow>
                      <Badge variant="brand">{card.status}</Badge>
                    </div>
                    <CardTitle className="text-base">{card.title}</CardTitle>
                    <CardDescription>Estimated annual performance</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    <div className="flex justify-between">
                      <Text as="span" tone="muted">Capacity:</Text>
                      <Text as="span" mono weight="medium">{card.capacity}</Text>
                    </div>
                    <div className="flex justify-between">
                      <Text as="span" tone="muted">Emissions:</Text>
                      <Text as="span" mono tone="success">{card.carbon}</Text>
                    </div>
                    <div className="flex justify-between">
                      <Text as="span" tone="muted">OpEx:</Text>
                      <Text as="span" mono weight="semibold">{card.cost}</Text>
                    </div>
                  </CardContent>
                </Card>
              </div>
            </CarouselItem>
          ))}
        </CarouselContent>
        <CarouselPrevious />
        <CarouselNext />
      </Carousel>
    </div>
  ),
}
