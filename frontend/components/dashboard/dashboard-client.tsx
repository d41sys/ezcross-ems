'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Building2, CheckCircle2, Clock, FlaskConical, History, Network, PencilLine, Plus, TrendingUp, XCircle } from 'lucide-react'

import { activityHref, activityVerb, runHref } from '@/components/dashboard/activity-feed'
import { CreateProjectEnvModal } from '@/components/dashboard/create-project-env-modal'
import { PanelLink } from '@/components/layout/side-panels'
import {
  DASHBOARD_ACTIVITY_ROWS,
  DASHBOARD_LAYOUT,
  DASHBOARD_LIST_ROWS,
  DashboardSkeleton,
} from '@/components/dashboard/dashboard-skeleton'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Link,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  Toolbar,
  ToolbarActions,
  ToolbarSearch,
} from '@/components/ui'
import { formatDate, formatRelativeTime } from '@/lib/formatters'
import { getEnvironments, getExperiments, type Environment, type Experiment } from '@/lib/api'
import { getActivity, type ActivityItem } from '@/lib/api/activity'
import { getSchedules, type Schedule } from '@/lib/api/schedules'
import { cn } from '@/lib/utils'

type KindFilter = 'ALL' | 'LEC' | 'BUILDING'

/** Activity page pre-filtered to forecast + optimisation runs. */
const ALL_RUNS_HREF = '/dashboard/activity?category=forecast&category=optimisation'

/** Schedules look forward: `in 5m`, `in 3h`, `due`. `formatRelativeTime` only covers the past. */
function formatNextRun(iso: string | null): string {
  if (!iso) return '—'
  const diff = new Date(iso).getTime() - Date.now()
  if (diff < 0) return 'due'
  if (diff < 60_000) return 'in <1m'
  if (diff < 3_600_000) return `in ${Math.round(diff / 60_000)}m`
  if (diff < 86_400_000) return `in ${Math.round(diff / 3_600_000)}h`
  return `in ${Math.round(diff / 86_400_000)}d`
}

function greeting(name: string | null | undefined): string {
  const hour = new Date().getHours()
  const salutation = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'
  return `${salutation}, ${name?.split(' ')[0] ?? 'there'}.`
}

// ── Section chrome ────────────────────────────────────────────────────────────

function SectionHeading({ id, title, count, action }: { id: string; title: string; count?: number; action?: ReactNode }) {
  return (
    <div className={DASHBOARD_LAYOUT.sectionHeading}>
      <div className="flex min-w-0 items-center gap-2">
        <Text as="h2" id={id} size="base" weight="semibold" leading="snug" truncate>
          {title}
        </Text>
        {count !== undefined ? (
          <Badge size="sm" variant="neutral" mono data-testid={`${id}-count`}>
            {count}
          </Badge>
        ) : null}
      </div>
      {action}
    </div>
  )
}

function ViewAll({ href, label }: { href: string; label: string }) {
  return (
    <Button asChild variant="ghost" size="sm">
      <Link href={href} animation="none" variant="subtle" aria-label={label}>
        View all
      </Link>
    </Button>
  )
}

// ── Environments ──────────────────────────────────────────────────────────────

function EnvironmentCard({ env }: { env: Environment }) {
  const isLec = env.environment_type === 'LEC'
  const isPublished = env.status === 'PUBLISHED'
  const simulations = Array.isArray(env.metadata?.simulation_rows) ? env.metadata.simulation_rows.length : 0
  const summary = [isLec ? 'Energy Community' : 'Building', env.country, simulations > 0 && `${simulations} sim${simulations === 1 ? '' : 's'}`]
    .filter(Boolean)
    .join(' · ')

  return (
    <Link
      href={`/environments/${env.id}`}
      animation="none"
      aria-label={`${env.name} environment — ${summary}`}
      className="flex rounded-lg text-(--text-default)"
    >
      <Card interactive arrow="right" tabIndex={-1} className={cn(DASHBOARD_LAYOUT.card, 'flex w-full flex-col justify-between p-5')}>
        <div className="flex min-w-0 items-start gap-3 pr-6">
          <span aria-hidden="true" className="mt-0.5 flex size-4 shrink-0 items-center justify-center text-(--text-soft) [&_svg]:size-4">
            {isLec ? <Network /> : <Building2 />}
          </span>
          <div className="flex min-w-0 flex-col gap-1">
            <Text size="sm" weight="semibold" leading="snug" truncate>
              {env.name}
            </Text>
            <Text variant="caption" truncate>
              {summary}
            </Text>
          </div>
        </div>
        {env.description ? (
          <Text variant="small" leading="relaxed" className="line-clamp-2">
            {env.description}
          </Text>
        ) : null}
        <div className="flex items-center justify-between gap-2">
          <Badge status={isPublished ? 'published' : 'draft'} size="xs" />
          <time dateTime={env.updated_at}>
            <Text variant="caption" mono>
              {formatDate(env.updated_at)}
            </Text>
          </time>
        </div>
      </Card>
    </Link>
  )
}

function EnvironmentsSection({ environments }: { environments: Environment[] }) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<KindFilter>('ALL')
  const needle = query.trim().toLowerCase()
  const visible = environments.filter(
    (env) =>
      (kind === 'ALL' || (kind === 'LEC') === (env.environment_type === 'LEC')) &&
      (!needle || `${env.name} ${env.description ?? ''} ${env.country}`.toLowerCase().includes(needle)),
  )

  return (
    <section aria-labelledby="dashboard-environments" className={DASHBOARD_LAYOUT.section}>
      <SectionHeading id="dashboard-environments" title="Environments" count={environments.length} />
      {environments.length === 0 ? (
        <EmptyState
          variant="dashed"
          icon={<Building2 />}
          title="No environments yet"
          description="Use the button above to create your first environment."
        />
      ) : (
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
            <div className={DASHBOARD_LAYOUT.cards} role="list" aria-label="Environment list" data-testid="dashboard-inner-panel">
              {visible.map((env) => (
                <div key={env.id} role="listitem" className="min-w-0">
                  <EnvironmentCard env={env} />
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  )
}

// ── Lists (framed tables) ─────────────────────────────────────────────────────

function RunsSection({ runs }: { runs: Experiment[] }) {
  return (
    <section aria-labelledby="dashboard-runs" className={DASHBOARD_LAYOUT.section}>
      <SectionHeading
        id="dashboard-runs"
        title="Recent runs"
        count={runs.length}
        action={<ViewAll href={ALL_RUNS_HREF} label="View all runs" />}
      />
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Engine</TableHead>
            <TableHead>Started</TableHead>
            <TableHead className="text-right">Status</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.length === 0 ? (
            <TableRow>
              <TableCell colSpan={4}>
                <EmptyState
                  size="compact"
                  icon={<FlaskConical />}
                  title="No runs yet"
                  description="Forecast and optimisation runs appear here."
                />
              </TableCell>
            </TableRow>
          ) : (
            runs.slice(0, DASHBOARD_LIST_ROWS).map((run) => {
              const href = runHref(run.id, run.service === 'optimisation' ? 'optimisation' : 'forecast', run.forecastTaskId)
              return (
                <TableRow key={run.id}>
                  <TableCell className="max-w-72">
                    {href ? (
                      <Link
                        href={href}
                        animation="none"
                        variant="subtle"
                        aria-label={`${run.name} run — ${run.status}`}
                        className="flex min-w-0 text-xs font-medium text-(--text-default) hover:text-(--accent-text)"
                      >
                        <Text as="span" variant="inherit" truncate>
                          {run.name}
                        </Text>
                      </Link>
                    ) : (
                      <Text as="span" size="xs" weight="medium" truncate className="block">
                        {run.name}
                      </Text>
                    )}
                  </TableCell>
                  <TableCell>
                    <Text as="span" variant="inherit" tone="soft">
                      {run.engineName} / {run.service}
                    </Text>
                  </TableCell>
                  <TableCell numeric className="text-left">
                    {formatDate(run.createdAt)}
                  </TableCell>
                  <TableCell className="text-right">
                    <Badge status={run.status} aria-label={`${run.status} status`} />
                  </TableCell>
                </TableRow>
              )
            })
          )}
        </TableBody>
      </Table>
    </section>
  )
}

function ScheduleStatusIcon({ status }: { status: string | undefined }) {
  if (status === 'failed') return <XCircle className="size-3.5 shrink-0 text-(--danger-solid)" aria-hidden="true" />
  if (status === 'running' || status === 'queued') return <Clock className="size-3.5 shrink-0 text-(--info-solid)" aria-hidden="true" />
  return (
    <CheckCircle2
      className={cn('size-3.5 shrink-0', status === 'completed' ? 'text-(--success-solid)' : 'text-(--text-muted)')}
      aria-hidden="true"
    />
  )
}

function SchedulesSection({ schedules }: { schedules: Schedule[] }) {
  return (
    <section aria-labelledby="dashboard-schedules" className={DASHBOARD_LAYOUT.section}>
      <SectionHeading
        id="dashboard-schedules"
        title="Scheduled runs"
        count={schedules.length}
        action={<ViewAll href="/schedules" label="View all scheduled runs" />}
      />
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Schedule</TableHead>
            <TableHead className="text-right">Next run</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {schedules.length === 0 ? (
            <TableRow>
              <TableCell colSpan={2}>
                <EmptyState size="compact" icon={<Clock />} title="No scheduled runs" description="Recurring forecasts show up here." />
              </TableCell>
            </TableRow>
          ) : (
            schedules.slice(0, DASHBOARD_LIST_ROWS).map((schedule) => {
              const lastRun = schedule.recentRuns[0]
              const running = lastRun?.status === 'running' || lastRun?.status === 'queued'
              return (
                <TableRow key={schedule.id}>
                  <TableCell className="max-w-52">
                    <Link
                      href="/schedules"
                      animation="none"
                      variant="subtle"
                      aria-label={`${schedule.name} — last run ${lastRun ? lastRun.status : 'none'}`}
                      className="flex min-w-0 items-center gap-2 text-xs font-medium text-(--text-default) hover:text-(--accent-text)"
                    >
                      <ScheduleStatusIcon status={lastRun?.status} />
                      <Text as="span" variant="inherit" truncate>
                        {schedule.name}
                      </Text>
                    </Link>
                  </TableCell>
                  <TableCell numeric className={cn(running && 'text-(--info-foreground)')}>
                    {!schedule.enabled ? 'paused' : running ? 'running' : formatNextRun(schedule.nextRunAt)}
                  </TableCell>
                </TableRow>
              )
            })
          )}
        </TableBody>
      </Table>
    </section>
  )
}

/** `activity` is null when the feed failed to load; the rest of the dashboard still renders. */
function RecentActivitySection({ activity }: { activity: ActivityItem[] | null }) {
  return (
    <section aria-labelledby="dashboard-recent" className={DASHBOARD_LAYOUT.section}>
      <SectionHeading
        id="dashboard-recent"
        title="Recent activity"
        action={<ViewAll href="/dashboard/activity" label="View all activity" />}
      />
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Change</TableHead>
            <TableHead className="text-right">When</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {activity === null || activity.length === 0 ? (
            <TableRow>
              <TableCell colSpan={2}>
                <EmptyState
                  size="compact"
                  icon={<History />}
                  title={activity === null ? 'Activity unavailable' : 'No recent activity'}
                  description={activity === null ? 'The change log could not be loaded.' : 'Changes to environments and runs show up here.'}
                />
              </TableCell>
            </TableRow>
          ) : (
            activity.map((item) => {
              const href = activityHref(item)
              const name = (
                <Text as="span" variant="inherit" truncate>
                  {item.objectName}
                </Text>
              )
              return (
                <TableRow key={item.id}>
                  <TableCell className="max-w-52">
                    <div className="flex min-w-0 flex-col">
                      {href ? (
                        item.objectType === 'dataset' ? (
                          <PanelLink
                            panel="data"
                            animation="none"
                            variant="subtle"
                            className="flex min-w-0 text-xs font-medium text-(--text-default) hover:text-(--accent-text)"
                          >
                            {name}
                          </PanelLink>
                        ) : (
                          <Link
                            href={href}
                            animation="none"
                            variant="subtle"
                            className="flex min-w-0 text-xs font-medium text-(--text-default) hover:text-(--accent-text)"
                          >
                            {name}
                          </Link>
                        )
                      ) : (
                        <Text as="span" size="xs" weight="medium" className="flex min-w-0">
                          {name}
                        </Text>
                      )}
                      <Text as="span" variant="caption" truncate>
                        {activityVerb(item)}
                      </Text>
                    </div>
                  </TableCell>
                  <TableCell numeric>
                    <time dateTime={item.occurredAt}>{formatRelativeTime(item.occurredAt)}</time>
                  </TableCell>
                </TableRow>
              )
            })
          )}
        </TableBody>
      </Table>
    </section>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

/** Dashboard home: header with portfolio stats, environments and runs, and a rail with schedules and recent activity. */
export function DashboardClient() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const token = session?.user?.accessToken
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [activity, setActivity] = useState<ActivityItem[] | null>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [showModal, setShowModal] = useState(false)

  useEffect(() => {
    let ignore = false

    async function load() {
      if (status === 'loading') return
      if (status === 'unauthenticated') {
        router.push('/auth/login')
        return
      }
      if (!token) {
        setLoading(false)
        return
      }

      const [environmentResult, experimentData, scheduleData, activityData] = await Promise.all([
        getEnvironments(token).then(
          (data) => ({ data, error: null }),
          (loadError: unknown) => ({ data: [] as Environment[], error: loadError instanceof Error ? loadError.message : String(loadError) }),
        ),
        getExperiments(token).catch(() => [] as Experiment[]),
        getSchedules(token).catch(() => [] as Schedule[]),
        getActivity(token, { limit: DASHBOARD_ACTIVITY_ROWS }).then(
          (page) => page.items,
          () => null,
        ),
      ])
      if (ignore) return
      setEnvironments(environmentResult.data)
      setError(environmentResult.error)
      setExperiments(experimentData)
      setSchedules(scheduleData)
      setActivity(activityData)
      setLoading(false)
    }

    void load()
    return () => {
      ignore = true
    }
    // The token, not the session object: the object is replaced on every session refresh.
  }, [router, token, status])

  if (status === 'loading' || loading) {
    return <DashboardSkeleton label="Loading dashboard overview" />
  }

  const published = environments.filter((env) => env.status === 'PUBLISHED').length
  const engines = new Set(experiments.map((experiment) => experiment.engineName)).size

  return (
    <>
      <DashboardPageShell
        data-testid="dashboard-overview"
        header={
          <PageHeader
            title={greeting(session?.user?.name)}
            description="Your environments, runs and scheduled work at a glance."
            actions={
              <>
                <Button asChild variant="secondary" size="sm">
                  <Link href="/forecasting/new" animation="none" variant="subtle" className="text-(--text-default)">
                    <TrendingUp aria-hidden="true" />
                    New forecast
                  </Link>
                </Button>
                <Button type="button" size="sm" onClick={() => setShowModal(true)}>
                  <Plus aria-hidden="true" />
                  New environment
                </Button>
              </>
            }
            stats={[
              { testId: 'dashboard-kpi-portfolio', label: 'Total environments', value: environments.length, sublabel: 'All in portfolio', icon: <Building2 /> },
              { testId: 'dashboard-kpi-published', label: 'Published', value: published, sublabel: 'Ready to use', icon: <CheckCircle2 />, tone: 'success' },
              { testId: 'dashboard-kpi-drafts', label: 'Draft', value: environments.length - published, sublabel: 'Being configured', icon: <PencilLine />, tone: 'warning' },
              {
                testId: 'dashboard-kpi-runs',
                label: 'Runs',
                value: experiments.length,
                sublabel: engines > 0 ? `${engines} engine${engines === 1 ? '' : 's'}` : 'None yet',
                icon: <FlaskConical />,
                tone: 'blue',
              },
            ]}
          />
        }
      >
        {error ? <Alert variant="danger" description={`Failed to load environments: ${error}`} /> : null}

        <div className={DASHBOARD_LAYOUT.main}>
          <div className={DASHBOARD_LAYOUT.column}>
            <EnvironmentsSection environments={environments} />
            <RunsSection runs={experiments} />
          </div>
          <div className={DASHBOARD_LAYOUT.column}>
            <SchedulesSection schedules={schedules} />
            <RecentActivitySection activity={activity} />
          </div>
        </div>
      </DashboardPageShell>

      {showModal ? <CreateProjectEnvModal onClose={() => setShowModal(false)} token={token} /> : null}
    </>
  )
}
