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
import {
  hasPendingApprovals,
  latestRedoableEdit,
  latestUndoableEdit,
  type AgentEditRecord,
} from '@/lib/agent/edit-history'
import { ezcWireSource, isEzcWireSourceEnabled } from '@/lib/agent/ezc-wire-source'
import { restSource } from '@/lib/agent/rest-source'
import type { AgentModel } from '@/lib/agent/frames'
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
  /** Opens the sign-in of the model's account; a no-op when the source has none. */
  signInToModel: () => Promise<void>
  /** The model that answers the next message, with the ones to pick from; `null` before it is known. */
  model: AgentModel | null
  /** Picks a model, and optionally its reasoning level; a no-op when the source has no choice. */
  setModel: (id: string, level?: string) => Promise<void>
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
  /** True while at least one blocking approval request awaits Allow/Deny. */
  hasPendingApproval: boolean
  /** Edit id currently running an undo/redo handler, if any. */
  pendingEditId: string | null
  /** Last error surfaced while undoing or redoing an agent edit. */
  editError: string | null
  /** Dismisses the current edit error alert. */
  clearEditError: () => void
  /** True when a workbench undo callback is wired into AgentProvider. */
  canUndoEdits: boolean
  /** True when a workbench redo callback is wired into AgentProvider. */
  canRedoEdits: boolean
  /** Undoes the latest applied agent edit in strict LIFO order. */
  undoEdit: (id?: string) => Promise<boolean>
  /** Re-applies the next undone agent edit in strict LIFO order. */
  redoEdit: (id?: string) => Promise<boolean>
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
  /** Injectable transport; defaults to {@link ezcWireSource}, or {@link restSource} when `NEXT_PUBLIC_EZC_WIRE_SOURCE=0`. */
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
  /** Pluggable workbench callback invoked when the user undoes an agent edit. */
  onUndoAgentEdit?: (record: AgentEditRecord) => Promise<void> | void
  /** Pluggable workbench callback invoked when the user redoes an undone agent edit. */
  onRedoAgentEdit?: (record: AgentEditRecord) => Promise<void> | void
}

export function AgentProvider({
  children,
  source: sourceProp,
  store: storeProp,
  initialOpen = false,
  initialDraft = '',
  initialExpanded = false,
  initialConversationId = null,
  onUndoAgentEdit,
  onRedoAgentEdit,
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
  const [model, setModelState] = useState(() => store.getSnapshot().model)
  const [hasPendingApproval, setHasPendingApproval] = useState(() =>
    hasPendingApprovals(store.getSnapshot().questions),
  )
  const [pendingEditId, setPendingEditId] = useState<string | null>(null)
  const [editError, setEditError] = useState<string | null>(null)
  const [queue, setQueue] = useState<QueuedMessage[]>([])
  const [queuePaused, setQueuePaused] = useState<QueuePauseReason | null>(null)
  /** Failed turn the user already resumed past via Send next; it no longer pauses the queue. */
  const ackedFailureRef = useRef<string | null>(null)
  const sendLock = useRef(false)
  const editBusyRef = useRef(false)
  const onUndoRef = useRef(onUndoAgentEdit)
  const onRedoRef = useRef(onRedoAgentEdit)
  const disconnectRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    onUndoRef.current = onUndoAgentEdit
    onRedoRef.current = onRedoAgentEdit
  }, [onUndoAgentEdit, onRedoAgentEdit])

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
      const snap = store.getSnapshot()
      setWorking(snap.working)
      setModelState(snap.model)
      setHasPendingApproval(hasPendingApprovals(snap.questions))
      if (snap.editHistory.length === 0) setEditError(null)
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
    const { plan, questions } = store.getSnapshot()
    if (!token || !plan || hasPendingApprovals(questions)) return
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
      if (!token || hasPendingApprovals(store.getSnapshot().questions)) return
      await withLock(async () => {
        await source.updateInput(field, value)
      })
    },
    [source, store, token, withLock],
  )

  const canUndoEdits = Boolean(onUndoAgentEdit)
  const canRedoEdits = Boolean(onRedoAgentEdit)

  const clearEditError = useCallback(() => setEditError(null), [])

  const undoEdit = useCallback(
    async (id?: string) => {
      if (editBusyRef.current) return false
      const { editHistory, questions } = store.getSnapshot()
      if (hasPendingApprovals(questions)) return false
      const latest = latestUndoableEdit(editHistory)
      if (!latest || (id !== undefined && latest.id !== id)) return false
      const handler = onUndoRef.current
      if (!handler) {
        setEditError(`Cannot undo ${latest.target}: no undo handler is connected.`)
        return false
      }
      editBusyRef.current = true
      setPendingEditId(latest.id)
      setEditError(null)
      try {
        await handler(latest)
        store.undoEdit(latest.id)
        return true
      } catch (err) {
        const message = err instanceof Error && err.message.trim() ? err.message : `Could not undo ${latest.target}.`
        setEditError(message)
        return false
      } finally {
        editBusyRef.current = false
        setPendingEditId(null)
      }
    },
    [store],
  )

  const redoEdit = useCallback(
    async (id?: string) => {
      if (editBusyRef.current) return false
      const { editHistory, questions } = store.getSnapshot()
      if (hasPendingApprovals(questions)) return false
      const latest = latestRedoableEdit(editHistory)
      if (!latest || (id !== undefined && latest.id !== id)) return false
      const handler = onRedoRef.current
      if (!handler) {
        setEditError(`Cannot redo ${latest.target}: no redo handler is connected.`)
        return false
      }
      editBusyRef.current = true
      setPendingEditId(latest.id)
      setEditError(null)
      try {
        await handler(latest)
        store.redoEdit(latest.id)
        return true
      } catch (err) {
        const message = err instanceof Error && err.message.trim() ? err.message : `Could not redo ${latest.target}.`
        setEditError(message)
        return false
      } finally {
        editBusyRef.current = false
        setPendingEditId(null)
      }
    },
    [store],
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
    setEditError(null)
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
        setEditError(null)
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

  const signInToModel = useCallback(async () => {
    await source.signInToModel?.()
  }, [source])

  const setModel = useCallback(
    async (id: string, level?: string) => {
      await source.setModel?.(id, level)
    },
    [source],
  )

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
  // unless paused by a failed send, a failed/aborted last turn, or a pending approval gate.
  useEffect(() => {
    if (pending || hasPendingApproval || !token || queuePaused) return
    const { next, rest } = dequeueMessage(queue)
    if (!next) return
    const failed = lastFailedTurn(store)
    if (failed && failed.id !== ackedFailureRef.current) {
      setQueuePaused(failed.reason)
      return
    }
    setQueue(rest)
    drainOne(next)
  }, [pending, hasPendingApproval, queue, queuePaused, drainOne, store, token])

  const sendNextQueued = useCallback(() => {
    if (pending || hasPendingApproval || !token) return
    const { next, rest } = dequeueMessage(queue)
    ackedFailureRef.current = lastFailedTurn(store)?.id ?? null
    setQueuePaused(null)
    if (!next) return
    setQueue(rest)
    drainOne(next)
  }, [pending, hasPendingApproval, queue, drainOne, store, token])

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
      signInToModel,
      model,
      setModel,
      answer,
      approvePlan,
      cancelRun,
      updateInput,
      newConversation,
      loadConversation,
      capabilities: source.capabilities,
      hasPendingApproval,
      pendingEditId,
      editError,
      clearEditError,
      canUndoEdits,
      canRedoEdits,
      undoEdit,
      redoEdit,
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
      signInToModel,
      model,
      setModel,
      answer,
      approvePlan,
      cancelRun,
      updateInput,
      newConversation,
      loadConversation,
      source.capabilities,
      hasPendingApproval,
      pendingEditId,
      editError,
      clearEditError,
      canUndoEdits,
      canRedoEdits,
      undoEdit,
      redoEdit,
    ],
  )

  return (
    <AgentStoreContext.Provider value={store}>
      <AgentContext.Provider value={value}>{children}</AgentContext.Provider>
    </AgentStoreContext.Provider>
  )
}

/** The signed-in person's token, or `null`; also `null` where the transcript is drawn without the provider. */
export function useAgentToken(): string | null {
  return useContext(AgentContext)?.token ?? null
}

/** Sends a question, or queues it while the agent is at work; `null` where there is no agent to ask. */
export function useAgentAsk(): ((text: string) => void) | null {
  const agent = useContext(AgentContext)
  if (!agent) return null
  const { pending, hasPendingApproval, enqueue, send } = agent
  return text => {
    if (pending || hasPendingApproval) enqueue(text)
    // A refused send has shown its own error turn.
    else void send(text).catch(() => {})
  }
}

export function useAgent() {
  const ctx = useContext(AgentContext)
  if (!ctx) throw new Error('useAgent must be used within AgentProvider')
  return ctx
}
