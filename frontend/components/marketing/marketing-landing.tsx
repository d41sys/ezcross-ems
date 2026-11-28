import {
  Badge,
  Button,
  Card,
  Link,
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'

interface Stage {
  readonly id: string
  readonly ordinal: string
  readonly label: string
  readonly heading: string
  readonly lede: string
}

const STAGES: readonly Stage[] = [
  {
    id: 'intake',
    ordinal: '1.0',
    label: 'Intake',
    heading: 'Define the district scope',
    lede: 'Start from the site. Group buildings, establish baseline demand, and upload the asset assumptions you already hold.',
  },
  {
    id: 'compose',
    ordinal: '2.0',
    label: 'Compose',
    heading: 'Configure the asset mix',
    lede: 'Solar, storage, mobility, and thermal assets in one environment. Each asset carries its own market-service eligibility rules.',
  },
  {
    id: 'simulate',
    ordinal: '3.0',
    label: 'Simulate',
    heading: 'Run the annual model',
    lede: 'Hourly resolution across a full year, so seasonal behaviour and peak coincidence show up in the results rather than in an assumption.',
  },
  {
    id: 'qualify',
    ordinal: '4.0',
    label: 'Qualify',
    heading: 'Score market eligibility',
    lede: 'Market rules, grid tariffs, and service-eligibility criteria are pre-loaded per country. No re-export, no second tool.',
  },
] as const

const INTAKE_INPUTS: readonly { readonly key: string; readonly value: string }[] = [
  { key: 'Building groups', value: 'Baseline demand per group' },
  { key: 'Asset assumptions', value: 'Uploaded from your own sheets' },
  { key: 'Connection limits', value: 'Import / export capacity' },
] as const

interface Asset {
  readonly name: string
  readonly dot: string
  readonly desc: string
  readonly tags: readonly string[]
}

/* Dot colours reference semantic node tokens from globals.css */
const ASSETS: readonly Asset[] = [
  {
    name: 'Solar PV',
    dot: 'bg-(--node-pv)',
    desc: 'Rooftop and ground-mount generation with hourly irradiance modelling and curtailment logic.',
    tags: ['Day-ahead', 'Intraday', 'Self-consumption'],
  },
  {
    name: 'Battery storage',
    dot: 'bg-(--node-bess)',
    desc: 'Grid-scale and behind-the-meter batteries with state-of-charge constraints and degradation curves.',
    tags: ['FCR', 'aFRR', 'mFRR', 'Peak shaving'],
  },
  {
    name: 'EV charging',
    dot: 'bg-(--node-elec-demand)',
    desc: 'Smart and V2G charging with fleet scheduling, grid-tariff optimisation, and occupancy profiles.',
    tags: ['V2G', 'Demand response'],
  },
  {
    name: 'Heat pump',
    dot: 'bg-(--node-heat-pump)',
    desc: 'Space heating and cooling with thermal inertia modelling and district-heating network integration.',
    tags: ['Demand flex', 'mFRR', 'DSO services'],
  },
  {
    name: 'CHP / micro-CHP',
    dot: 'bg-(--node-boiler)',
    desc: 'Combined heat and power with fuel-cost modelling and electricity export contracts.',
    tags: ['Balancing', 'Peak capacity'],
  },
  {
    name: 'Grid connection',
    dot: 'bg-(--node-grid)',
    desc: 'Connection capacity, peak-demand contracts, congestion-zone overlays, and import/export limits.',
    tags: ['Congestion', 'Capacity contracts'],
  },
] as const

interface Market {
  readonly country: string
  readonly operator: string
  readonly reserves: string
  readonly spot: string
}

const MARKETS: readonly Market[] = [
  {
    country: 'Netherlands',
    operator: 'TenneT',
    reserves: 'FCR · aFRR · mFRR',
    spot: 'APX day-ahead · EPEX intraday',
  },
  {
    country: 'Sweden',
    operator: 'Svenska Kraftnät',
    reserves: 'FCR-N · FCR-D · aFRR',
    spot: 'Nord Pool day-ahead',
  },
  {
    country: 'Belgium',
    operator: 'Elia',
    reserves: 'R1 · R2 · R3',
    spot: 'Belpex · congestion management',
  },
] as const

const SECTION = 'mx-auto w-full max-w-[1280px] px-5 md:px-8'
const RULE = 'border-t border-(--border-default)'

function StageHead({ stage }: { stage: Stage }) {
  return (
    <div className="max-w-[54ch]">
      <Text variant="eyebrow">
        {stage.ordinal} · {stage.label}
      </Text>
      <Text
        as="h2"
        variant="heading"
        size="3xl"
        weight="semibold"
        className="mt-3 text-[clamp(1.75rem,3.2vw,2.5rem)] leading-tight tracking-tight [overflow-wrap:anywhere]"
      >
        {stage.heading}
      </Text>
      <Text tone="soft" size="base" className="mt-4 leading-relaxed">
        {stage.lede}
      </Text>
    </div>
  )
}

export function MarketingLanding() {
  return (
    <div className="flex flex-col w-full">
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <section className={`${SECTION} pt-14 pb-20 md:pt-20 md:pb-28`}>
        <div className="flex flex-wrap items-center gap-4">
          <Badge variant="neutral" size="lg" mono>
            EU-funded FaaS platform
          </Badge>
          <Text tone="muted" size="sm">
            Netherlands · Sweden · Belgium
          </Text>
        </div>

        <div className="mt-8 grid grid-cols-1 gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)] lg:items-end">
          <div className="min-w-0">
            <Text
              as="h1"
              variant="display"
              className="text-[clamp(2.5rem,5.5vw,4.5rem)] leading-[1.03] font-bold tracking-tight [overflow-wrap:anywhere]"
            >
              District energy orchestration for planners.
            </Text>
          </div>

          <div className="min-w-0">
            <Text tone="soft" size="lg" className="text-lg leading-relaxed">
              Move from district site intake to simulation-ready portfolios, forecasting,
              optimization, and market qualification without switching tools.
            </Text>

            <div className="mt-8 flex flex-wrap items-center gap-3">
              <Button asChild size="lg">
                <Link href="/auth/register" animation="arrow" className="whitespace-nowrap">
                  Launch dashboard
                </Link>
              </Button>
              <Button asChild variant="outline" size="lg">
                <Link href="/demos" animation="grow" className="whitespace-nowrap">
                  See demo sites
                </Link>
              </Button>
            </div>
          </div>
        </div>
      </section>

      {/* ── Stage index — workflow promise and in-page navigation ─────────── */}
      <nav className={`${SECTION} pb-16 md:pb-24`} aria-label="Platform workflow stages">
        <ol className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {STAGES.map((stage) => (
            <li key={stage.id} className="min-w-0 list-none">
              <Link href={`#${stage.id}`} animation="none" className="group flex h-full rounded-lg text-left">
                <Card interactive tabIndex={-1} className="flex h-full w-full flex-col items-start justify-between gap-0 p-5">
                  <div>
                    <Text variant="eyebrow" className="group-hover:text-(--text-default) transition-colors">
                      {stage.ordinal}
                    </Text>
                    <Text size="base" weight="semibold" className="mt-2 text-(--text-default)">
                      {stage.label}
                    </Text>
                  </div>
                  <Text tone="soft" size="sm" leading="snug" className="mt-3">
                    {stage.heading}
                  </Text>
                </Card>
              </Link>
            </li>
          ))}
        </ol>
      </nav>

      {/* ── 1.0 Intake ───────────────────────────────────────────────────── */}
      <section id={STAGES[0].id} className={`${SECTION} ${RULE} scroll-mt-24 py-16 md:py-24`}>
        <StageHead stage={STAGES[0]} />
        <div className="mt-10 grid grid-cols-1 sm:grid-cols-3 gap-5 max-w-[68ch]">
          {INTAKE_INPUTS.map((input) => (
            <Card key={input.key} className="p-5">
              <Text variant="eyebrow">{input.key}</Text>
              <Text size="base" weight="medium" className="mt-2 text-(--text-default)">
                {input.value}
              </Text>
            </Card>
          ))}
        </div>
      </section>

      {/* ── 2.0 Compose — feature grid with Card ─────────────────────────── */}
      <section id={STAGES[1].id} className={`${SECTION} ${RULE} scroll-mt-24 py-16 md:py-24`}>
        <StageHead stage={STAGES[1]} />
        <div className="mt-10 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-6">
          {ASSETS.map((asset) => (
            <Card key={asset.name} className="flex flex-col justify-between p-5">
              <div>
                <div className="flex items-center gap-2.5 mb-3">
                  <span aria-hidden="true" className={cn('h-2.5 w-2.5 rounded-full shrink-0', asset.dot)} />
                  <Text weight="semibold" size="base">
                    {asset.name}
                  </Text>
                </div>
                <Text tone="soft" size="sm" leading="relaxed">
                  {asset.desc}
                </Text>
              </div>
              <div className="flex flex-wrap gap-1.5 mt-5 pt-4 border-t border-(--border-subtle)">
                {asset.tags.map((tag) => (
                  <Badge key={tag} variant="neutral" size="sm">
                    {tag}
                  </Badge>
                ))}
              </div>
            </Card>
          ))}
        </div>
      </section>

      {/* ── 3.0 Simulate — earned figure with arithmetic ─────────────────── */}
      <section id={STAGES[2].id} className={`${SECTION} ${RULE} scroll-mt-24 py-16 md:py-28`}>
        <StageHead stage={STAGES[2]} />
        <Card className="mt-10 p-8 md:p-12">
          <div className="flex flex-col sm:flex-row items-baseline gap-6 sm:gap-10">
            <Text
              as="span"
              mono
              className="text-numeric text-[clamp(3.5rem,10vw,6.5rem)] leading-none font-light tracking-tight text-(--text-default)"
            >
              8,760
            </Text>
            <div className="min-w-0">
              <Text size="xl" weight="semibold">
                hourly timesteps per annual simulation
              </Text>
              <Text tone="muted" size="sm" mono className="mt-2 text-numeric">
                365 days × 24 hours
              </Text>
            </div>
          </div>
        </Card>
      </section>

      {/* ── 4.0 Qualify — real tabular data in framed Table ──────────────── */}
      <section id={STAGES[3].id} className={`${SECTION} ${RULE} scroll-mt-24 py-16 md:py-24`}>
        <StageHead stage={STAGES[3]} />
        <div className="mt-10 overflow-x-auto">
          <Table framed className="min-w-[44rem] text-left">
            <TableCaption className="sr-only">
              Grid operator, reserve services, and spot markets per supported country
            </TableCaption>
            <TableHeader>
              <TableRow>
                {['Country', 'Grid operator', 'Reserve services', 'Spot market'].map((head) => (
                  <TableHead key={head} scope="col" className="h-auto pb-3.5">
                    {head}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {MARKETS.map((market) => (
                <TableRow key={market.country}>
                  <TableCell className="py-4 pr-8 text-base font-semibold tracking-tight text-(--text-default)">
                    {market.country}
                  </TableCell>
                  <TableCell className="py-4 pr-8">
                    {market.operator}
                  </TableCell>
                  <TableCell className="py-4 pr-8 text-numeric">
                    {market.reserves}
                  </TableCell>
                  <TableCell className="py-4">
                    {market.spot}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>

      {/* ── Close / CTA section ──────────────────────────────────────────── */}
      <section className={`${SECTION} ${RULE} py-20 md:py-28`}>
        <Card className="p-8 md:p-12 border-(--border-default) bg-(--surface-subtle)">
          <div className="max-w-[52ch]">
            <Text variant="eyebrow">
              Get started
            </Text>
            <Text
              as="h2"
              variant="heading"
              size="3xl"
              weight="semibold"
              className="mt-3 text-[clamp(1.75rem,3.2vw,2.5rem)] leading-tight tracking-tight [overflow-wrap:anywhere]"
            >
              Begin at stage 1.0 with your own district.
            </Text>
            <Text tone="soft" size="base" className="mt-3 leading-relaxed">
              Create an account to configure your district assets, run 8,760-hour simulations,
              and qualify for European energy flexibility markets.
            </Text>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <Button asChild size="lg">
                <Link href="/auth/register" animation="arrow" className="whitespace-nowrap">
                  Launch dashboard
                </Link>
              </Button>
              <Button asChild variant="outline" size="lg">
                <Link href="/demos" animation="grow" className="whitespace-nowrap">
                  See demo sites
                </Link>
              </Button>
            </div>
          </div>
        </Card>
      </section>
    </div>
  )
}
