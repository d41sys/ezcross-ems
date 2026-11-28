'use client'

import { createContext, createElement, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { useSession } from 'next-auth/react'
import { getExplanationBlock } from '@/lib/api/experiment-explanations'
import { ApiError } from '@/lib/api/core'
import type { ExplanationBlock } from '@/types/explanation-artifact'

type BlockStatus = 'loading' | 'ready' | 'error'

type BlockFetcher = (artifactId: number, blockId: string, token: string) => Promise<ExplanationBlock>

const BlockFetcherContext = createContext<BlockFetcher>(getExplanationBlock)

/** Blocks are immutable per artifact: one request per block; failures leave the cache so Retry refetches. */
function createCachedFetcher(): BlockFetcher {
  const cache = new Map<string, Promise<ExplanationBlock>>()
  return (artifactId, blockId, token) => {
    const key = `${artifactId}/${blockId}`
    let request = cache.get(key)
    if (!request) {
      request = getExplanationBlock(artifactId, blockId, token)
      request.catch(() => cache.delete(key))
      cache.set(key, request)
    }
    return request
  }
}

/**
 * Shares block requests between every module inside one Explanation Lab, so the guided answer,
 * charts, cohort rail and assistant read one request per block instead of each fetching a copy.
 */
export function ExplanationBlocksProvider({ children }: { children: ReactNode }) {
  const [fetcher] = useState(createCachedFetcher)
  return createElement(BlockFetcherContext.Provider, { value: fetcher }, children)
}

interface Loaded {
  key: string
  blocks: Record<string, ExplanationBlock | null>
  failed: boolean
}

/**
 * Fetches explanation blocks for one artifact. A 404 resolves the block to `null` (absent → the
 * caller's empty state). Other failures of `required` blocks set `error` (retryable); `optional`
 * blocks resolve to `null` on any failure.
 */
export function useExplanationBlocks(artifactId: number | undefined, required: string[], optional: string[] = []) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const fetchBlock = useContext(BlockFetcherContext)
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [attempt, setAttempt] = useState(0)
  const key = `${artifactId}|${required.join(',')}|${optional.join(',')}|${attempt}`

  useEffect(() => {
    if (!token || !artifactId) return
    let cancelled = false
    const [, req, opt] = key.split('|').map(ids => (ids ? ids.split(',') : []))
    const fetchAll = (ids: string[], swallow: boolean) =>
      Promise.all(
        ids.map(id =>
          fetchBlock(artifactId, id, token).then(
            block => [id, block] as const,
            (err: unknown) => {
              // A missing block (404) is absent data, not a failure; optional blocks never fail.
              if (swallow || (err instanceof ApiError && err.status === 404)) return [id, null] as const
              throw err
            },
          ),
        ),
      )
    Promise.all([fetchAll(req, false), fetchAll(opt, true)])
      .then(([r, o]) => {
        if (!cancelled) setLoaded({ key, blocks: Object.fromEntries([...r, ...o]), failed: false })
      })
      .catch(() => {
        if (!cancelled) setLoaded({ key, blocks: {}, failed: true })
      })
    return () => {
      cancelled = true
    }
  }, [artifactId, token, key, fetchBlock])

  const retry = useCallback(() => setAttempt(n => n + 1), [])

  // Blocks from a previous artifact/attempt never leak into the current one.
  const current = loaded?.key === key ? loaded : null
  const status: BlockStatus = current == null ? 'loading' : current.failed ? 'error' : 'ready'
  return { blocks: current?.blocks ?? {}, status, retry }
}
