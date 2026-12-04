'use client'

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useSession } from 'next-auth/react'
import { dequeueMessage, enqueueMessage, removeQueuedMessage, type QueuedMessage } from '@/lib/agent/composer'
import { ezcWireSource, isEzcWireSourceEnabled } from '@/lib/agent/ezc-wire-source'
import { restSource } from '@/lib/agent/rest-source'
import type { QuestionAnswer } from '@/lib/agent/questions'
import type { AgentSource } from '@/lib/agent/source'
import { AgentStore } from '@/lib/agent/store'
import { AgentStoreContext } from '@/lib/agent/use-agent-store'

interface AgentContextValue {
  isOpen: boolean
  open: () => void
  close: () => void
  toggle: () => void
  /** Full-workspace chat focus mode (hides the left pane so the Agent panel fills the window). */
  fullView: boolean
  openFullView: () => void
  exitFullView: () => void
  toggleFullView: () => void
  /** Optimistic prompt text shown while a newly submitted turn is creating/starting. */
  pendingPrompt: string | null
  /** Session-only drawer width expand (~440px → ~720px). */
  expanded: boolean
  toggleExpanded: () => void
  /** Session access token; the only place the agent UI reads the session. */
  token: string | null
  /** Composer text, shared so suggestions can prefill it. */
  draft: string
  setDraft: (text: string) => void
  /** True while a send/approve/load round-trip holds the single-flight lock or the store is working. */
  pending: boolean
  send: (text: string) => Promise<boolean>
  /** True between `agent_start` and `agent_end`. */
  working: boolean
  /** Follow-ups typed while the agent works, FIFO; the oldest is sent once the agent is idle. */
  queue: readonly QueuedMessage[]
  enqueue: (text: string) => void
  removeQueued: (id: number) => void
  /**
   * Set when draining stops: a queued send threw, or the last assistant turn
   * ended with `error`/`aborted`. Only {@link sendNextQueued} clears it.
   */
  queuePaused: QueuePauseReason | null
  /** Clears the pause and sends the oldest queued message. */
  sendNextQueued: () => void
  /** Aborts the running turn; a no-op when the source cannot abort. */
  abort: () => Promise<void>
  /** Sends answered open questions as one message; resolves false when nothing was sent. Rejects on transport failure. */
  answer: (pairs: readonly QuestionAnswer[]) => Promise<boolean>
  approvePlan: () => Promise<void>
  /** Requests cancellation of the current run; not locked, so it works while a turn is pending. */
  cancelRun: () => Promise<void>
  updateInput: (field: string, value: unknown) => Promise<void>
  newConversation: () => Promise<void>
  loadConversation: (id: number) => Promise<void>
  /** Source capabilities (Stop / streaming UI). */
  capabilities: AgentSource['capabilities']
}

const AgentContext = createContext<AgentContextValue | null>(null)

export type QueuePauseReason = 'error' | 'aborted'

/** Id + reason of the last assistant message when it ended with `error`/`aborted`. */
function lastFailedTurn(store: AgentStore): { id: string; reason: QueuePauseReason } | null {
  const { entries } = store.getSnapshot()
  for (let i = entries.length - 1; i >= 0; i--) {
    const entry = entries[i]
    if (entry.type !== 'message' || entry.message.role !== 'assistant') continue
    const reason = entry.message.stopReason
    return reason === 'error' || reason === 'aborted' ? { id: entry.id, reason } : null
  }
  return null
}

export interface AgentProviderProps {
  children: ReactNode
  /** Injectable transport; defaults to {@link restSource}, or {@link ezcWireSource} when `NEXT_PUBLIC_EZC_WIRE_SOURCE=1`. */
  source?: AgentSource
  /** Injectable store (pre-seeded in stories/tests). */
  store?: AgentStore
  initialOpen?: boolean
  initialDraft?: string
  initialExpanded?: boolean
  /**
   * Conversation id already present on a pre-seeded store. Kept on the REST
   * source so prompt/approve hit the seeded thread without reloading history.
   */
  initialConversationId?: number | null
}

export function AgentProvider({
  children,
  source: sourceProp,
  store: storeProp,
  initialOpen = false,
  initialDraft = '',
  initialExpanded = false,
  initialConversationId = null,
}: AgentProviderProps) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? null
  const [store] = useState(() => storeProp ?? new AgentStore())

  // Transport-owned values are read by commands, not rendering. Factories do not connect.
  const [ownedTransport] = useState(() => {
    let accessToken = token
    let conversationId = initialConversationId ?? store.getSnapshot().conversation?.id ?? null
    const source = isEzcWireSourceEnabled()
      ? ezcWireSource({
          getToken: () => accessToken,
          name: 'drawer',
          onPhase: phase => store.setPhase(phase),
        })
      : restSource({
          getToken: () => accessToken,
          getConversationId: () => conversationId,
          setConversationId: id => {
            conversationId = id
          },
        })
    return {
      source,
      setToken(nextToken: string | null) {
        accessToken = nextToken
      },
      resetConversation() {
        conversationId = null
      },
    }
  })
  useEffect(() => {
    ownedTransport.setToken(token)
  }, [ownedTransport, token])
  const source = sourceProp ?? ownedTransport.source

  const [isOpen, setIsOpen] = useState(initialOpen)
  const [fullView, setFullView] = useState(false)
  const [expanded, setExpanded] = useState(initialExpanded)
  const [draft, setDraft] = useState(initialDraft)
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null)
  const [lockPending, setLockPending] = useState(false)
  const [working, setWorking] = useState(() => store.getSnapshot().working)
  const [queue, setQueue] = useState<QueuedMessage[]>([])
  const [queuePaused, setQueuePaused] = useState<QueuePauseReason | null>(null)
  /** Failed turn the user already resumed past via Send next; it no longer pauses the queue. */
  const ackedFailureRef = useRef<string | null>(null)
  const sendLock = useRef(false)
  const disconnectRef = useRef<(() => void) | null>(null)

  const open = useCallback(() => setIsOpen(true), [])
  const close = useCallback(() => {
    setIsOpen(false)
    setFullView(false)
  }, [])
  const toggle = useCallback(() => {
    setIsOpen(prev => {
      if (prev) setFullView(false)
      return !prev
    })
  }, [])
  const openFullView = useCallback(() => {
    setIsOpen(true)
    setFullView(true)
  }, [])
  const exitFullView = useCallback(() => setFullView(false), [])
  const toggleFullView = useCallback(() => setFullView(prev => !prev), [])
  const toggleExpanded = useCallback(() => setExpanded(prev => !prev), [])

  useEffect(() => {
    const handler = () => setIsOpen(prev => !prev)
    window.addEventListener('agent:toggle', handler as EventListener)
    return () => window.removeEventListener('agent:toggle', handler as EventListener)
  }, [])

  useEffect(() => {
    return store.subscribe(() => {
      setWorking(store.getSnapshot().working)
    })
  }, [store])

  useEffect(() => {
    disconnectRef.current?.()
    // Bind emit only (null): do not load history or clear a pre-seeded conversation id.
    disconnectRef.current = source.connect(null, frame => store.apply(frame))
    return () => {
      disconnectRef.current?.()
      disconnectRef.current = null
      if (!storeProp) store.dispose()
    }
  }, [source, store, storeProp])

  const withLock = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    if (sendLock.current) return undefined
    sendLock.current = true
    setLockPending(true)
    try {
      return await fn()
    } finally {
      sendLock.current = false
      setLockPending(false)
    }
  }, [])

  const send = useCallback(
    async (text: string) => {
      const content = text.trim()
      if (!content || !token) return false
      setPendingPrompt(content)
      try {
        const result = await withLock(async () => {
          await source.prompt(content)
          return true
        })
        return result === true
      } finally {
        setPendingPrompt(null)
      }
    },
    [source, token, withLock],
  )

  const answer = useCallback(
    async (pairs: readonly QuestionAnswer[]) => {
      if (!token || !pairs.some(p => p.answer.trim())) return false
      const result = await withLock(async () => {
        await source.answer(pairs)
        return true
      })
      return result === true
    },
    [source, token, withLock],
  )

  const approvePlan = useCallback(async () => {
    const { plan } = store.getSnapshot()
    if (!token || !plan) return
    await withLock(async () => {
      await source.approvePlan({ id: plan.id, version: plan.version, content_hash: plan.content_hash })
    })
  }, [source, store, token, withLock])

  const cancelRun = useCallback(async () => {
    const { run } = store.getSnapshot()
    if (!token || !run) return
    await source.cancelRun(run.id)
  }, [source, store, token])

  const updateInput = useCallback(
    async (field: string, value: unknown) => {
      if (!token) return
      await withLock(async () => {
        await source.updateInput(field, value)
      })
    },
    [source, token, withLock],
  )

  const newConversation = useCallback(async () => {
    if (source.newConversation) {
      // The session lives on the host: it starts the new one and every tab gets the empty snapshot.
      // No reconnect, it would pull the old session's transcript first.
      const started = await withLock(() => source.newConversation!())
      if (started !== true) return
    } else if (sendLock.current) {
      return
    }
    ownedTransport.resetConversation()
    store.reset()
    setDraft('')
    setQueue([])
    setQueuePaused(null)
    if (!source.newConversation) {
      disconnectRef.current?.()
      disconnectRef.current = source.connect(null, frame => store.apply(frame))
    }
  }, [source, store, ownedTransport, withLock])

  const loadConversation = useCallback(
    async (id: number) => {
      if (!token) return
      await withLock(async () => {
        store.reset()
        setDraft('')
        setQueue([])
        setQueuePaused(null)
        disconnectRef.current?.()
        disconnectRef.current = source.connect(id, frame => store.apply(frame))
        // connect kicks off async history load; release the lock after a tick so
        // the source can emit agent_start before further sends. History load uses
        // store.working for pending UI.
      })
    },
    [source, store, token, withLock],
  )

  const pending = lockPending || working

  const enqueue = useCallback((text: string) => setQueue(q => enqueueMessage(q, text)), [])
  const removeQueued = useCallback((id: number) => setQueue(q => removeQueuedMessage(q, id)), [])
  const abort = useCallback(async () => {
    if (source.capabilities.abort) await source.abort()
  }, [source])

  useEffect(() => {
    store.setQueuedCount(queue.length)
  }, [store, queue.length])

  const drainOne = useCallback(
    (next: QueuedMessage) => {
      void send(next.text).then(
        sent => {
          if (!sent) setQueue(q => [next, ...q])
        },
        () => {
          setQueue(q => [next, ...q])
          setQueuePaused('error')
        },
      )
    },
    [send],
  )

  // Drain one queued follow-up whenever the agent goes idle (after `agent_end`),
  // unless paused by a failed send or a failed/aborted last turn.
  useEffect(() => {
    if (pending || !token || queuePaused) return
    const { next, rest } = dequeueMessage(queue)
    if (!next) return
    const failed = lastFailedTurn(store)
    if (failed && failed.id !== ackedFailureRef.current) {
      setQueuePaused(failed.reason)
      return
    }
    setQueue(rest)
    drainOne(next)
  }, [pending, queue, queuePaused, drainOne, store, token])

  const sendNextQueued = useCallback(() => {
    if (pending || !token) return
    const { next, rest } = dequeueMessage(queue)
    ackedFailureRef.current = lastFailedTurn(store)?.id ?? null
    setQueuePaused(null)
    if (!next) return
    setQueue(rest)
    drainOne(next)
  }, [pending, queue, drainOne, store, token])

  const value = useMemo<AgentContextValue>(
    () => ({
      isOpen,
      open,
      close,
      toggle,
      fullView,
      openFullView,
      exitFullView,
      toggleFullView,
      pendingPrompt,
      expanded,
      toggleExpanded,
      token,
      draft,
      setDraft,
      pending,
      send,
      working,
      queue,
      enqueue,
      removeQueued,
      queuePaused,
      sendNextQueued,
      abort,
      answer,
      approvePlan,
      cancelRun,
      updateInput,
      newConversation,
      loadConversation,
      capabilities: source.capabilities,
    }),
    [
      isOpen,
      open,
      close,
      toggle,
      fullView,
      openFullView,
      exitFullView,
      toggleFullView,
      pendingPrompt,
      expanded,
      toggleExpanded,
      token,
      draft,
      pending,
      send,
      working,
      queue,
      enqueue,
      removeQueued,
      queuePaused,
      sendNextQueued,
      abort,
      answer,
      approvePlan,
      cancelRun,
      updateInput,
      newConversation,
      loadConversation,
      source.capabilities,
    ],
  )

  return (
    <AgentStoreContext.Provider value={store}>
      <AgentContext.Provider value={value}>{children}</AgentContext.Provider>
    </AgentStoreContext.Provider>
  )
}

export function useAgent() {
  const ctx = useContext(AgentContext)
  if (!ctx) throw new Error('useAgent must be used within AgentProvider')
  return ctx
}
