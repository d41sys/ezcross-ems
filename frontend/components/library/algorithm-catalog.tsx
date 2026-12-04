'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import Link from 'next/link'
import { Cpu } from '@/components/ui/solar-icons'
import { Alert, AlertDescription, Badge, Button, EmptyState, PageHeader, Skeleton, Text } from '@/components/ui'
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
 * (the same lists the experiment wizard offers). Shown in its own tab.
 */
export function AlgorithmCatalog({ service, title, description, start }: AlgorithmCatalogProps) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const [groups, setGroups] = useState<EngineAlgorithms[] | null>(null)
  const [error, setError] = useState<string | null>(null)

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
  }, [token, service])

  const shown = groups?.filter((group) => group.algorithms === null || group.algorithms.length > 0)

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={title}
        description={description}
        actions={
          <Button asChild size="sm">
            <Link href={start.href}>{start.label}</Link>
          </Button>
        }
      />

      {error && (
        <Alert variant="danger">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {!error && shown === undefined && (
        <div className="flex flex-col gap-3" role="status" aria-label="Loading algorithms">
          <Skeleton className="h-5 w-40" />
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
        </div>
      )}

      {shown?.length === 0 && (
        <EmptyState icon={<Cpu className="size-6" strokeWidth={1.5} />} title="No algorithms available" description="No engine offers algorithms for this service yet." />
      )}

      {shown?.map(({ engine, algorithms }) => (
        <section key={engine.id} aria-labelledby={`engine-${engine.id}`} className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Text as="h2" id={`engine-${engine.id}`} variant="heading" weight="semibold">
              {engine.name}
            </Text>
            {engine.licenseStatus === 'unlicensed' && <Badge variant="warning" size="xs">Unlicensed</Badge>}
          </div>
          {engine.description && (
            <Text size="sm" tone="soft">
              {engine.description}
            </Text>
          )}
          {algorithms === null ? (
            <Alert variant="danger">
              <AlertDescription>The algorithms of {engine.name} could not be loaded.</AlertDescription>
            </Alert>
          ) : (
            <ul className="divide-y divide-(--border-subtle) rounded-lg border border-(--border-default)">
              {algorithms.map((algorithm) => (
                <li key={algorithm.id} className="flex flex-col gap-0.5 px-4 py-3">
                  <Text as="span" weight="medium">
                    {algorithm.name}
                  </Text>
                  {algorithm.description && (
                    <Text as="span" size="sm" tone="soft">
                      {algorithm.description}
                    </Text>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  )
}
