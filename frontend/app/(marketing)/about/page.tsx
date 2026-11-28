import { Badge, Card, Text } from '@/components/ui'

const SUPPORTED_MARKETS = [
  {
    country: 'Netherlands (NL)',
    services: 'TenneT aFRR, FCR, DAM, GOPACS, imbalance settlement',
  },
  {
    country: 'Sweden (SE)',
    services: 'SVK FCR-D, aFRR, day-ahead Nordpool',
  },
  {
    country: 'Belgium (BE)',
    services: 'Elia mFRR, FCR, Belpex day-ahead',
  },
] as const

export default function AboutPage() {
  return (
    <div className="max-w-3xl mx-auto px-5 py-16 md:py-24">
      <Badge variant="neutral" size="md" mono className="mb-4">
        CETP-2023-00493
      </Badge>
      <Text as="h1" variant="display" className="mb-6">
        About DigiRES
      </Text>

      <div className="space-y-8 text-(--text-muted)">
        <Text size="xl" className="leading-relaxed text-(--text-default)">
          DigiRES is an EU-funded Flexibility-as-a-Service (FaaS) platform designed to help
          prosumers and aggregators plan, optimise, and monetise multi-energy flexibility in
          districts.
        </Text>

        <section className="space-y-3">
          <Text as="h2" variant="heading" size="xl" className="text-(--text-default)">
            The Challenge
          </Text>
          <Text tone="soft" className="leading-relaxed">
            As renewable energy penetration increases across Europe, grid operators face growing
            challenges managing variability. Districts with solar PV, batteries, heat pumps, EV
            chargers, and CHPs hold significant untapped flexibility, but accessing flexibility
            markets requires sophisticated modelling and market expertise.
          </Text>
        </section>

        <section className="space-y-3">
          <Text as="h2" variant="heading" size="xl" className="text-(--text-default)">
            Our Approach
          </Text>
          <Text tone="soft" className="leading-relaxed">
            Inspired by leading energy planning tools, DigiRES provides an integrated workflow:
            place buildings on a map, configure energy assets, calculate 24-hour flexibility
            profiles, check market eligibility, and compare optimisation scenarios in one
            unified platform.
          </Text>
        </section>

        <section className="space-y-4">
          <Text as="h2" variant="heading" size="xl" className="text-(--text-default)">
            Supported Markets
          </Text>
          <Text tone="soft">The platform covers 11+ flexibility market services across three countries:</Text>
          <div className="grid grid-cols-1 gap-3">
            {SUPPORTED_MARKETS.map((m) => (
              <Card key={m.country} className="p-4 bg-(--surface-subtle)">
                <Text weight="semibold" className="text-(--text-default)">
                  {m.country}
                </Text>
                <Text size="sm" tone="soft" className="mt-1">
                  {m.services}
                </Text>
              </Card>
            ))}
          </div>
        </section>

        <section className="space-y-3">
          <Text as="h2" variant="heading" size="xl" className="text-(--text-default)">
            EU Funding
          </Text>
          <Text tone="soft" className="leading-relaxed">
            DigiRES is funded under EU project <Text as="span" mono className="text-numeric font-medium text-(--text-default)">CETP-2023-00493</Text>. Four pilot sites across Amsterdam,
            Rotterdam, Malmö, and Ghent demonstrate real-world district flexibility management.
          </Text>
        </section>
      </div>

      <Card className="mt-12 p-6">
        <Text weight="semibold" className="text-(--text-default)">
          EU-funded project <Text as="span" mono className="text-numeric">CETP-2023-00493</Text>
        </Text>
        <Text size="sm" tone="soft" className="mt-1">
          Advancing district-level flexibility for a sustainable energy system
        </Text>
      </Card>
    </div>
  )
}
