'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import Link from 'next/link'
import { Cpu, Layers, Plus, Sparkles } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  Badge,
  Button,
  EmptyState,
  ForecastingAlgorithmsIcon,
  OptimizationAlgorithmsIcon,
  PageHeader,
  Skeleton,
  Text,
} from '@/components/ui'
import { getAlgorithms, getEngines, type Algorithm, type Engine, type ServiceType } from '@/lib/api/experiments'

export interface AlgorithmCatalogProps {
  /** Which algorithms to list: the forecasting ones or the optimisation ones. */
  service: ServiceType
  title: string
  description: string
  /** Where a run with these algorithms is started. */
  start: { href: string; label: string }
}

interface EngineAlgorithms {
  engine: Engine
  /** Null when this engine's algorithms could not be read. */
  algorithms: Algorithm[] | null
}

/**
 * The algorithms the engines offer for one service, grouped by engine, as read from the backend
 * (the same lists the experiment wizard offers). Shown in its own resource tab.
 */
export function AlgorithmCatalog({ service, title, description, start }: AlgorithmCatalogProps) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const [groups, setGroups] = useState<EngineAlgorithms[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  const catalogKey = `${token ?? ''}|${service}`
  const [prevCatalogKey, setPrevCatalogKey] = useState(catalogKey)
  if (prevCatalogKey !== catalogKey) {
    setPrevCatalogKey(catalogKey)
    setError(null)
  }

  useEffect(() => {
    if (!token) return
    let ignore = false
    getEngines(token)
      .then((engines) =>
        Promise.all(
          engines.map(async (engine): Promise<EngineAlgorithms> => ({
            engine,
            algorithms: await getAlgorithms(engine.id, service, token).catch(() => null),
          })),
        ),
      )
      .then(
        (loaded) => {
          if (!ignore) {
            setError(null)
            setGroups(loaded)
          }
        },
        () => !ignore && setError('Failed to load algorithms.'),
      )
    return () => {
      ignore = true
    }
  }, [token, service, reloadKey])

  const handleRetry = () => {
    setError(null)
    setReloadKey((k) => k + 1)
  }

  const shown = groups?.filter((group) => group.algorithms === null || group.algorithms.length > 0)
  const failedEngines = (groups ?? [])
    .filter((group) => group.algorithms === null)
    .map((group) => group.engine.name)
  const loading = !error && shown === undefined
  const totalAlgorithms = (shown ?? []).reduce((sum, group) => sum + (group.algorithms?.length ?? 0), 0)
  const ServiceIcon = service === 'forecasting' ? ForecastingAlgorithmsIcon : OptimizationAlgorithmsIcon
  const serviceLabel = service === 'forecasting' ? 'Forecasting' : 'Optimisation'

  return (
    <div className="flex flex-col gap-3">
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
        <PageHeader
          size="sm"
          title={title}
          description={description}
          actions={
            <Button asChild size="sm" className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5">
              <Link href={start.href}>
                <Plus aria-hidden="true" />
                {start.label}
              </Link>
            </Button>
          }
          stats={[
            { label: 'Active engines', value: loading ? '–' : (shown?.length ?? 0), sublabel: 'Connected solvers & runners', icon: <Cpu />, tone: 'blue' },
            { label: 'Available algorithms', value: loading ? '–' : totalAlgorithms, sublabel: 'Ready for new runs', icon: <Sparkles />, tone: 'success' },
            { label: 'Service', value: serviceLabel, sublabel: 'Catalog scope', icon: <Layers />, tone: 'violet' },
          ]}
        />
      </div>

      {error && (
        <Alert
          variant="danger"
          action={
            <Button type="button" variant="outline" size="sm" onClick={handleRetry}>
              Retry
            </Button>
          }
        >
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {!error && failedEngines.length > 0 && (
        <Alert
          variant="warning"
          title="Some engines could not be loaded"
          description={`Failed to load algorithms from ${failedEngines.join(', ')}.`}
          action={
            <Button type="button" variant="outline" size="sm" onClick={handleRetry}>
              Retry
            </Button>
          }
        />
      )}

      {loading && (
        <div
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4 shadow-none"
          role="status"
          aria-label="Loading algorithms"
        >
          <div className="mb-3 flex items-center gap-2">
            <Skeleton className="size-7 rounded-[7px]" />
            <Skeleton className="h-4 w-40 rounded" />
          </div>
          <div className="grid gap-2.5 md:grid-cols-2">
            <Skeleton className="h-20 w-full rounded-[9px]" />
            <Skeleton className="h-20 w-full rounded-[9px]" />
            <Skeleton className="h-20 w-full rounded-[9px]" />
            <Skeleton className="h-20 w-full rounded-[9px]" />
          </div>
        </div>
      )}

      {shown?.length === 0 && (
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
          <EmptyState
            variant="dashed"
            size="compact"
            icon={<Cpu className="size-5" />}
            title="No algorithms available"
            description="No engine offers algorithms for this service yet."
          />
        </div>
      )}

      {shown?.map(({ engine, algorithms }) => (
        <section
          key={engine.id}
          aria-labelledby={`engine-${engine.id}`}
          className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-(--border-subtle) px-4 py-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-7 shrink-0 items-center justify-center rounded-[7px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
              >
                <ServiceIcon className="size-3.5" />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <Text as="h2" id={`engine-${engine.id}`} size="sm" weight="semibold" className="text-(--text-default)">
                    {engine.name}
                  </Text>
                  {algorithms !== null && (
                    <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                      {algorithms.length}
                    </span>
                  )}
                  {engine.licenseStatus === 'unlicensed' && <Badge variant="warning" size="xs">Unlicensed</Badge>}
                </div>
                {engine.description && (
                  <Text size="xs" tone="muted" className="mt-0.5">
                    {engine.description}
                  </Text>
                )}
              </div>
            </div>
          </div>

          <div className="p-3.5">
            {algorithms === null ? (
              <Alert variant="danger" size="compact">
                <AlertDescription>The algorithms of {engine.name} could not be loaded.</AlertDescription>
              </Alert>
            ) : (
              <ul className="grid gap-2.5 md:grid-cols-2">
                {algorithms.map((algorithm) => (
                  <li
                    key={algorithm.id}
                    className="flex items-start gap-3 rounded-[9px] border border-(--border-subtle) bg-(--surface-bg) px-3.5 py-3 transition-[border-color,background-color] duration-150 hover:border-(--border-default) hover:bg-(--surface-subtle)/40"
                  >
                    <span
                      aria-hidden="true"
                      className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-[7px] border border-(--border-subtle) bg-(--surface-subtle) text-(--text-muted)"
                    >
                      <ServiceIcon className="size-3.5" />
                    </span>
                    <div className="flex min-w-0 flex-1 flex-col gap-1">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <Text as="span" size="xs" weight="semibold" className="text-(--text-default)">
                          {algorithm.name}
                        </Text>
                        <Text
                          as="span"
                          size="xs"
                          mono
                          tone="muted"
                          className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[10px]"
                        >
                          {algorithm.id}
                        </Text>
                      </div>
                      {algorithm.description && (
                        <Text as="span" size="xs" tone="soft" leading="relaxed">
                          {algorithm.description}
                        </Text>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      ))}
    </div>
  )
}
