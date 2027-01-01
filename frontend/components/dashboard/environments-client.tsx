'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { useSession } from 'next-auth/react'

import { CopyEnvironmentDialog } from '@/components/dashboard/copy-environment-dialog'
import { CreateProjectEnvModal } from '@/components/dashboard/create-project-env-modal'
import {
  Alert,
  ArrowUpRightWorkbenchIcon,
  Badge,
  BuildingEnvIcon,
  Button,
  Card,
  CheckWorkbenchIcon,
  CommunityEnvIcon,
  CopyWorkbenchIcon,
  EmptyState,
  EnvironmentsIcon,
  Input,
  Link,
  MicrogridEnvIcon,
  PageHeader,
  PlusWorkbenchIcon,
  SearchWorkbenchIcon,
  Skeleton,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  type PageHeaderStat,
  type WorkbenchIcon,
} from '@/components/ui'
import { formatDate } from '@/lib/formatters'
import { getEnvironments, type Environment } from '@/lib/api'

/** The environment grid, shared by the list and its loading state. */
const CARDS = 'grid gap-3 sm:grid-cols-2 xl:grid-cols-3'

type KindFilter = 'ALL' | 'LEC' | 'BUILDING'

// Solar Linear icons shared with Home's configuration and inventory rows.
const TYPES: Record<Environment['environment_type'], { label: string; icon: WorkbenchIcon; tone: 'electric_demand' | 'market_price' | 'heat_demand' }> = {
  BUILDING: { label: 'Building', icon: BuildingEnvIcon, tone: 'electric_demand' },
  LEC: { label: 'Energy community', icon: CommunityEnvIcon, tone: 'market_price' },
  GRID_NETWORK: { label: 'Grid network', icon: MicrogridEnvIcon, tone: 'heat_demand' },
}

/**
 * One environment: what it is, what it says about itself, then three labelled facts.
 * The whole card is the link; hover darkens its hairline and pressing washes it, with no shadow and no moving arrow.
 * The copy button lies over the card's corner: a link cannot hold a button.
 */
function EnvironmentCard({ env, onCopy }: { env: Environment; onCopy: () => void }) {
  const type = TYPES[env.environment_type]
  const isPublished = env.status === 'PUBLISHED'
  const simulations = Array.isArray(env.metadata?.simulation_rows) ? env.metadata.simulation_rows.length : 0
  const facts = [
    { label: 'Country', value: env.country },
    { label: 'Experiments', value: simulations > 0 ? String(simulations) : 'None' },
    { label: 'Updated', value: <time dateTime={env.updated_at}>{formatDate(env.updated_at)}</time> },
  ]

  return (
    <div className="relative h-full">
      <Link
        href={`/environments/${env.id}`}
        animation="none"
        aria-label={`${env.name} environment, ${type.label}, ${isPublished ? 'published' : 'draft'}`}
        className="group/env flex h-full rounded-xl text-(--text-default)"
      >
        <Card
          rounded="xl"
          className="flex w-full flex-col gap-3 border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none transition-[border-color,background-color] duration-150 group-hover/env:border-(--border-strong)"
        >
          {/* Name, type, description and facts share one left edge. Each type has its own tone; the status keeps its lifecycle tone and dot. */}
          <div className="flex min-w-0 items-start justify-between gap-2.5 pr-7.5">
            <div className="flex min-w-0 flex-1 flex-col items-start gap-1.5">
              <div className="flex max-w-full items-center gap-1.5">
                <Text size="sm" weight="semibold" leading="snug" truncate className="max-w-full">
                  {env.name}
                </Text>
                <ArrowUpRightWorkbenchIcon
                  aria-hidden="true"
                  className="size-3.5 shrink-0 text-(--text-muted) opacity-0 transition-opacity duration-150 group-hover/env:opacity-100 group-focus-visible/env:opacity-100 motion-reduce:transition-none"
                />
              </div>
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
          <dl className="grid grid-cols-3 gap-3 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2">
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
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="bare"
            aria-label={`Make a copy of ${env.name}`}
            className="absolute top-2.5 right-2.5 size-7 rounded-sm text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3.5"
            onClick={onCopy}
          >
            <CopyWorkbenchIcon aria-hidden="true" />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Make a copy</TooltipContent>
      </Tooltip>
    </div>
  )
}

/** The searchable grid of environments. */
function EnvironmentList({
  environments,
  onCreate,
  onCopy,
}: {
  environments: Environment[]
  onCreate: () => void
  onCopy: (env: Environment) => void
}) {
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
      <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<BuildingEnvIcon />}
          title="No environments yet"
          description="Create your first environment to model buildings, energy communities, and assets."
          action={
            <Button
              type="button"
              size="sm"
              className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5"
              onClick={onCreate}
            >
              <PlusWorkbenchIcon aria-hidden="true" />
              New environment
            </Button>
          }
        />
      </section>
    )
  }

  return (
    <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none">
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-(--border-subtle) px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5">
            <Text as="h2" size="sm" weight="semibold" className="text-(--text-default)">
              Workspace environments
            </Text>
            <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
              {visible.length}
            </span>
          </div>
          <ToggleGroup
            type="single"
            size="sm"
            equalWidth
            value={kind}
            onValueChange={(next) => next && setKind(next as KindFilter)}
            aria-label="Environment type"
          >
            <ToggleGroupItem value="ALL">All</ToggleGroupItem>
            <ToggleGroupItem value="LEC">Communities</ToggleGroupItem>
            <ToggleGroupItem value="BUILDING">Buildings</ToggleGroupItem>
          </ToggleGroup>
        </div>

        <div className="relative w-full sm:w-56">
          <SearchWorkbenchIcon
            className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-(--text-muted)"
            aria-hidden="true"
          />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search environments"
            aria-label="Search environments"
            className="h-7 rounded-md pl-8 text-xs"
          />
        </div>
      </div>

      <div className="p-3.5">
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
          <TooltipProvider delayDuration={200}>
            <div className={CARDS} role="list" aria-label="Environment list" data-testid="dashboard-inner-panel">
              {visible.map((env) => (
                <div key={env.id} role="listitem" className="min-w-0">
                  <EnvironmentCard env={env} onCopy={() => onCopy(env)} />
                </div>
              ))}
            </div>
          </TooltipProvider>
        )}
      </div>
    </section>
  )
}

function Page({
  actions,
  stats,
  loading = false,
  children,
}: {
  actions: ReactNode
  stats?: PageHeaderStat[]
  loading?: boolean
  children: ReactNode
}) {
  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            size="sm"
            loading={loading}
            title="Environments"
            description="Open an environment to set up its energy system and run forecasting and optimisation."
            actions={actions}
            stats={stats}
          />
        </div>
        {children}
      </div>
    </div>
  )
}

function CardsSkeleton() {
  return (
    <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
      <div className={CARDS} role="status" aria-label="Loading environments">
        {Array.from({ length: 3 }, (_, index) => (
          <div
            key={index}
            className="flex flex-col gap-3 rounded-xl border border-(--border-subtle) bg-(--surface-bg) p-3.5"
          >
            <div className="flex items-start justify-between gap-2.5 pr-7.5">
              <div className="flex flex-col gap-1.5">
                <Skeleton className="h-4 w-32 rounded" />
                <Skeleton className="h-5 w-24 rounded-full" />
              </div>
              <Skeleton className="h-5 w-14 rounded-full" />
            </div>
            <div className="flex flex-col gap-1.5">
              <Skeleton className="h-3 w-full rounded" />
              <Skeleton className="h-3 w-3/4 rounded" />
            </div>
            <div className="grid grid-cols-3 gap-3 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2">
              {Array.from({ length: 3 }, (_, j) => (
                <div key={j} className="flex flex-col gap-1">
                  <Skeleton className="h-2.5 w-10 rounded" />
                  <Skeleton className="h-3.5 w-14 rounded" />
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

const SKELETON_STATS: PageHeaderStat[] = ['Total environments', 'Communities', 'Buildings', 'Published'].map((label) => ({
  label,
  value: '',
}))

/** The route's loading state: the page with its cards still to come. */
export function EnvironmentsSkeleton() {
  return (
    <Page loading actions={<Skeleton className="h-7 w-36 shrink-0 rounded-md" />} stats={SKELETON_STATS}>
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
  const [copying, setCopying] = useState<Environment | null>(null)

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
  const list = environments ?? []
  const communityCount = list.filter((env) => env.environment_type === 'LEC').length
  const buildingCount = list.filter((env) => env.environment_type === 'BUILDING').length
  const publishedCount = list.filter((env) => env.status === 'PUBLISHED').length

  return (
    <>
      <Page
        actions={
          <Button type="button" size="sm" onClick={() => setShowModal(true)}>
            <PlusWorkbenchIcon aria-hidden="true" />
            New environment
          </Button>
        }
        stats={[
          { label: 'Total environments', value: loading ? '–' : list.length, sublabel: 'In this workspace', icon: <EnvironmentsIcon />, tone: 'blue' },
          { label: 'Communities', value: loading ? '–' : communityCount, sublabel: 'Multi-building LECs', icon: <CommunityEnvIcon />, tone: 'violet' },
          { label: 'Buildings', value: loading ? '–' : buildingCount, sublabel: 'Single-site models', icon: <BuildingEnvIcon />, tone: 'warning' },
          { label: 'Published', value: loading ? '–' : publishedCount, sublabel: 'Ready for experiments', icon: <CheckWorkbenchIcon />, tone: 'success' },
        ]}
      >
        {error ? <Alert variant="danger" description={`Failed to load environments: ${error}`} /> : null}
        {loading ? (
          <CardsSkeleton />
        ) : error ? null : (
          <EnvironmentList environments={list} onCreate={() => setShowModal(true)} onCopy={setCopying} />
        )}
      </Page>

      {showModal ? <CreateProjectEnvModal onClose={() => setShowModal(false)} token={token} /> : null}
      {copying && token ? <CopyEnvironmentDialog environment={copying} token={token} onClose={() => setCopying(null)} /> : null}
    </>
  )
}
