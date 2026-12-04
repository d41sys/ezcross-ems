'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { useSession } from 'next-auth/react'
import { Building2, Network, Plus, UsersRound, type LucideIcon } from 'lucide-react'

import { CreateProjectEnvModal } from '@/components/dashboard/create-project-env-modal'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Link,
  PageHeader,
  Skeleton,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  Toolbar,
  ToolbarActions,
  ToolbarSearch,
} from '@/components/ui'
import { formatDate } from '@/lib/formatters'
import { getEnvironments, type Environment } from '@/lib/api'

/** The environment grid, shared by the list and its loading state. */
const CARDS = 'grid gap-4 sm:grid-cols-2 xl:grid-cols-3'

type KindFilter = 'ALL' | 'LEC' | 'BUILDING'

// The icons Home's configuration uses for the same types.
const TYPES: Record<Environment['environment_type'], { label: string; icon: LucideIcon; tone: 'electric_demand' | 'market_price' | 'heat_demand' }> = {
  BUILDING: { label: 'Building', icon: Building2, tone: 'electric_demand' },
  LEC: { label: 'Energy community', icon: UsersRound, tone: 'market_price' },
  GRID_NETWORK: { label: 'Grid network', icon: Network, tone: 'heat_demand' },
}

/**
 * One environment: what it is, what it says about itself, then three labelled facts.
 * The whole card is the link; hover darkens its hairline and pressing washes it, with no shadow and no moving arrow.
 */
function EnvironmentCard({ env }: { env: Environment }) {
  const type = TYPES[env.environment_type]
  const isPublished = env.status === 'PUBLISHED'
  const simulations = Array.isArray(env.metadata?.simulation_rows) ? env.metadata.simulation_rows.length : 0
  const facts = [
    { label: 'Country', value: env.country },
    { label: 'Experiments', value: simulations > 0 ? String(simulations) : 'None' },
    { label: 'Updated', value: <time dateTime={env.updated_at}>{formatDate(env.updated_at)}</time> },
  ]

  return (
    <Link
      href={`/environments/${env.id}`}
      animation="none"
      aria-label={`${env.name} environment, ${type.label}, ${isPublished ? 'published' : 'draft'}`}
      className="group/env flex h-full rounded-xl text-(--text-default)"
    >
      <Card
        rounded="xl"
        className="flex w-full flex-col gap-3 p-4 group-hover/env:border-(--border-strong) group-active/env:bg-(--surface-hover)"
      >
        {/* Name, type, description and facts share one left edge. Each type has its own tone; the status keeps its lifecycle tone and dot. */}
        <div className="flex min-w-0 items-start gap-3">
          <div className="flex min-w-0 flex-1 flex-col items-start gap-1.5">
            <Text size="sm" weight="semibold" leading="snug" truncate className="max-w-full">
              {env.name}
            </Text>
            <Badge variant={type.tone} icon={type.icon} size="xs">
              {type.label}
            </Badge>
          </div>
          <Badge status={isPublished ? 'published' : 'draft'} size="xs" />
        </div>
        {/* Two lines kept for the description, so every card's facts sit on one line across the row. */}
        <Text variant="small" leading="relaxed" className="line-clamp-2 min-h-[2lh] flex-1">
          {env.description}
        </Text>
        <dl className="grid grid-cols-3 gap-3 rounded-lg bg-(--surface-subtle) px-3 py-2.5">
          {facts.map((fact) => (
            <div key={fact.label} className="flex min-w-0 flex-col gap-0.5">
              <Text as="dt" variant="caption">
                {fact.label}
              </Text>
              <Text as="dd" size="sm" weight="medium" className="truncate tabular-nums">
                {fact.value}
              </Text>
            </div>
          ))}
        </dl>
      </Card>
    </Link>
  )
}

/** The searchable grid of environments. */
function EnvironmentList({ environments }: { environments: Environment[] }) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<KindFilter>('ALL')
  const needle = query.trim().toLowerCase()
  const visible = environments.filter(
    (env) =>
      (kind === 'ALL' || (kind === 'LEC') === (env.environment_type === 'LEC')) &&
      (!needle || `${env.name} ${env.description ?? ''} ${env.country}`.toLowerCase().includes(needle)),
  )

  if (environments.length === 0) {
    return (
      <EmptyState
        variant="dashed"
        icon={<Building2 />}
        title="No environments yet"
        description="Use the button above to create your first environment."
      />
    )
  }

  return (
    <>
      <Toolbar aria-label="Environment filters">
        <ToolbarSearch value={query} onValueChange={setQuery} placeholder="Search environments" />
        <ToolbarActions>
          <ToggleGroup
            type="single"
            size="sm"
            value={kind}
            onValueChange={(next) => next && setKind(next as KindFilter)}
            aria-label="Environment type"
          >
            <ToggleGroupItem value="ALL">All</ToggleGroupItem>
            <ToggleGroupItem value="LEC">Communities</ToggleGroupItem>
            <ToggleGroupItem value="BUILDING">Buildings</ToggleGroupItem>
          </ToggleGroup>
        </ToolbarActions>
      </Toolbar>
      {visible.length === 0 ? (
        <EmptyState
          size="compact"
          variant="dashed"
          title="No matching environments"
          description="Try another name or type."
          onReset={() => {
            setQuery('')
            setKind('ALL')
          }}
        />
      ) : (
        <div className={CARDS} role="list" aria-label="Environment list" data-testid="dashboard-inner-panel">
          {visible.map((env) => (
            <div key={env.id} role="listitem" className="min-w-0">
              <EnvironmentCard env={env} />
            </div>
          ))}
        </div>
      )}
    </>
  )
}

function Page({ actions, children }: { actions: ReactNode; children: ReactNode }) {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Environments"
          description="Open an environment to set up its energy system and run forecasting and optimisation."
          actions={actions}
        />
      }
    >
      {children}
    </DashboardPageShell>
  )
}

function CardsSkeleton() {
  return (
    <div className={CARDS} role="status" aria-label="Loading environments">
      {Array.from({ length: 3 }, (_, index) => (
        <Skeleton key={index} className="h-42.5 w-full rounded-xl" />
      ))}
    </div>
  )
}

/** The route's loading state: the page with its cards still to come. */
export function EnvironmentsSkeleton() {
  return (
    <Page actions={<Skeleton className="h-7 w-36 shrink-0" />}>
      <CardsSkeleton />
    </Page>
  )
}

/** Every environment of the workspace; opening one adds its tab to the top bar. */
export function EnvironmentsClient() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const [environments, setEnvironments] = useState<Environment[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [showModal, setShowModal] = useState(false)

  useEffect(() => {
    if (!token) return
    let ignore = false
    getEnvironments(token).then(
      (list) => {
        if (!ignore) setEnvironments(list)
      },
      (loadError: unknown) => {
        if (!ignore) setError(loadError instanceof Error ? loadError.message : String(loadError))
      },
    )
    return () => {
      ignore = true
    }
    // The token, not the session object: the object is replaced on every session refresh.
  }, [token])

  const loading = status === 'loading' || (token !== undefined && environments === null && error === null)

  return (
    <>
      <Page
        actions={
          <Button type="button" size="sm" onClick={() => setShowModal(true)}>
            <Plus aria-hidden="true" />
            New environment
          </Button>
        }
      >
        {error ? <Alert variant="danger" description={`Failed to load environments: ${error}`} /> : null}
        {loading ? <CardsSkeleton /> : error ? null : <EnvironmentList environments={environments ?? []} />}
      </Page>

      {showModal ? <CreateProjectEnvModal onClose={() => setShowModal(false)} token={token} /> : null}
    </>
  )
}
