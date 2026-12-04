'use client'

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import {
  ArrowRight,
  ArrowUp,
  Brain,
  Building2,
  Check,
  ChevronDown,
  CornerDownLeft,
  FileText,
  Gauge,
  Globe,
  Lightbulb,
  Mic,
  MicOff,
  Network,
  Paperclip,
  Plus,
  Sparkles,
  UsersRound,
  X,
  Zap,
  type LucideIcon,
} from 'lucide-react'

import { AGENT_PROMPT_SUGGESTIONS } from '@/components/agent/agent-composer'
import { useAgent } from '@/components/agent/agent-provider'
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Kbd,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Spinner,
  Switch,
  Text,
  Textarea,
} from '@/components/ui'
import type { Experiment } from '@/lib/api'
import { shouldSubmitOnEnter } from '@/lib/agent/composer'

export type ComposerMode = 'viewing' | 'ask' | 'create'
export type ThinkingMode = 'off' | 'standard' | 'deep'

interface AgentModelOption {
  id: string
  label: string
  shortLabel: string
  note: string
  contextWindow: number
}

const AGENT_MODELS: readonly AgentModelOption[] = [
  { id: 'claude-sonnet-4-5', label: 'Claude Sonnet 4.5', shortLabel: 'Sonnet 4.5', note: 'Fast · Balanced', contextWindow: 200_000 },
  { id: 'claude-opus-4-5', label: 'Claude Opus 4.5', shortLabel: 'Opus 4.5', note: 'Deep engineering', contextWindow: 200_000 },
  { id: 'gpt-5', label: 'GPT-5', shortLabel: 'GPT-5', note: 'Multi-step planning', contextWindow: 256_000 },
  { id: 'local-ollama', label: 'Local Ollama', shortLabel: 'Ollama', note: 'Private lab model', contextWindow: 64_000 },
]

const THINKING_MODES: readonly { id: ThinkingMode; label: string; hint: string }[] = [
  { id: 'off', label: 'Off', hint: 'Fastest direct answer' },
  { id: 'standard', label: 'Standard', hint: 'Balanced reasoning' },
  { id: 'deep', label: 'Deep', hint: 'Extended multi-step analysis' },
]

interface PromptCard {
  id: string
  title: string
  subtitle: string
  tags?: string
  icon: LucideIcon
  prompt: string
}

const CREATE_ENV_PRESETS: readonly PromptCard[] = [
  {
    id: 'lec',
    title: 'Residential energy community',
    subtitle: '4 homes, rooftop PV, EV & 100 kWh BESS',
    tags: 'LEC · PV · BESS · EV',
    icon: UsersRound,
    prompt: 'Create a new LEC environment in Eindhoven with 4 residential buildings, rooftop PV, EV chargers, and a shared 100 kWh battery',
  },
  {
    id: 'office',
    title: 'Commercial office building',
    subtitle: '50 kWp PV, 120 kWh BESS & heat pump',
    tags: 'Building · PV · HP',
    icon: Building2,
    prompt: 'Create a new building environment in NL for an office with 50 kWp solar PV, a 120 kWh battery, and a heat pump',
  },
  {
    id: 'microgrid',
    title: 'Industrial microgrid',
    subtitle: '200 kWp PV & 500 kWh peak shaving',
    tags: 'Grid · Peak shaving',
    icon: Network,
    prompt: 'Create a new grid network environment in NL with industrial load, 200 kWp PV, and a 500 kWh peak-shaving battery',
  },
  {
    id: 'custom',
    title: 'Custom environment from prompt',
    subtitle: 'Custom site, assets & tariffs',
    tags: 'Custom prompt',
    icon: Plus,
    prompt: 'Create a new environment named ',
  },
]

interface SpeechRecognitionLike {
  lang: string
  interimResults: boolean
  continuous: boolean
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: (() => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}

function getSpeechRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  if (typeof window === 'undefined') return null
  const w = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike
    webkitSpeechRecognition?: new () => SpeechRecognitionLike
  }
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export interface HomeComposerProps {
  run: Experiment | undefined
  siteName?: string
  context: string | null
  active: boolean
  onActiveChange: (active: boolean) => void
}

type LaunchPhase = null | 'creating' | 'handoff' | 'queued'

const EASE_EXPO = [0.22, 1, 0.36, 1] as const

/**
 * Home AI composer — 3-zone Spotlight architecture (Cursor / Claude / Raycast pattern):
 *  1. Top Context & Engine strip: unified scope pill ("Viewing …" / "Ask anything" / "Create new environment")
 *     + removable attachment chips on the left, compact Model & Thinking pill on the right.
 *  2. Breathable auto-expanding prompt canvas with drag-and-drop file support and inline launch animation.
 *  3. Perimeter action rail: Attach, Mic, Examples, New chat on the left; Usage % meter + Send anchor on the right.
 *  When focused, merges seamlessly with the attached suggestion drawer as one rounded-2xl spotlight surface.
 */
export function HomeComposer({ run, siteName, context, active, onActiveChange }: HomeComposerProps) {
  const { draft, setDraft, open, isOpen, send, pending, enqueue, newConversation } = useAgent()
  const reduceMotion = useReducedMotion()
  const wrapperRef = useRef<HTMLDivElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  const launchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const handoffTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // WebKit fires the confirming Enter keydown after `compositionend`; the reset waits a tick.
  const composingRef = useRef(false)

  const [mode, setMode] = useState<ComposerMode>('viewing')
  const [contextAware, setContextAware] = useState(true)
  const [modelId, setModelId] = useState<string>(AGENT_MODELS[0].id)
  const [thinking, setThinking] = useState<ThinkingMode>('standard')
  const [attachments, setAttachments] = useState<File[]>([])
  const [draggingFile, setDraggingFile] = useState(false)
  const [listening, setListening] = useState(false)
  const [voiceNote, setVoiceNote] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const [launchPhase, setLaunchPhase] = useState<LaunchPhase>(null)
  const [launchedPrompt, setLaunchedPrompt] = useState<string>('')
  const [sentCount, setSentCount] = useState(0)

  const empty = !draft.trim() && attachments.length === 0
  const selectedModel = AGENT_MODELS.find((m) => m.id === modelId) ?? AGENT_MODELS[0]
  const effectiveMode: ComposerMode = mode === 'viewing' && !context ? 'viewing' : mode

  // Run-specific example prompts (kept compatible with existing test & agent contracts).
  const prompts = useMemo(
    () =>
      run
        ? [
            `Explain the dispatch of EXP-${run.id}`,
            `What drove the result of EXP-${run.id}?`,
            `Compare EXP-${run.id} with my other runs`,
            `Find peak shaving and battery savings opportunities in EXP-${run.id}`,
          ]
        : AGENT_PROMPT_SUGGESTIONS,
    [run],
  )

  const analyzeCards = useMemo<readonly PromptCard[]>(() => {
    if (!run) {
      return AGENT_PROMPT_SUGGESTIONS.map((text, idx) => ({
        id: `general-${idx}`,
        title: text,
        subtitle: 'General EMS research & dispatch guidance',
        icon: Zap,
        prompt: text,
      }))
    }
    return [
      {
        id: 'explain',
        title: 'Explain dispatch',
        subtitle: `Hourly battery & grid schedule of EXP-${run.id}`,
        icon: Zap,
        prompt: `Explain the dispatch of EXP-${run.id}`,
      },
      {
        id: 'drivers',
        title: 'Cost & margin drivers',
        subtitle: `What drove the result of EXP-${run.id}?`,
        icon: Sparkles,
        prompt: `What drove the result of EXP-${run.id}?`,
      },
      {
        id: 'compare',
        title: 'Compare runs',
        subtitle: `Benchmark EXP-${run.id} against other runs`,
        icon: Globe,
        prompt: `Compare EXP-${run.id} with my other runs`,
      },
      {
        id: 'peaks',
        title: 'Peak & battery savings',
        subtitle: siteName ? `Find further savings for ${siteName}` : `Find peak shaving opportunities in EXP-${run.id}`,
        icon: Brain,
        prompt: `Find peak shaving and battery savings opportunities in EXP-${run.id}`,
      },
    ]
  }, [run, siteName])

  // Dismiss when clicking outside the composer (ignoring Radix portaled menus/popovers).
  useEffect(() => {
    if (!active) return
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null
      if (!target) return
      if (wrapperRef.current?.contains(target)) return
      if (target.closest('[data-radix-popper-content-wrapper], [role="menu"], [role="dialog"]')) return
      onActiveChange(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [active, onActiveChange])

  useEffect(() => {
    return () => {
      if (launchTimerRef.current) clearTimeout(launchTimerRef.current)
      if (handoffTimerRef.current) clearTimeout(handoffTimerRef.current)
      recognitionRef.current?.stop()
    }
  }, [])

  // Grow with the text; the CSS max-height stops it and the field scrolls from there.
  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [draft])

  const pickPrompt = (text: string) => {
    setFailed(false)
    setVoiceNote(null)
    setDraft(text)
    onActiveChange(false)
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(text.length, text.length)
    })
  }

  const selectMode = (next: ComposerMode) => {
    setMode(next)
    if (next === 'viewing') setContextAware(true)
    if (next === 'ask') setContextAware(false)
    if (next === 'create') {
      setContextAware(true)
      onActiveChange(true)
      requestAnimationFrame(() => inputRef.current?.focus())
    }
  }

  const toggleContextAware = (checked: boolean) => {
    setContextAware(checked)
    if (!checked && mode === 'viewing') setMode('ask')
    if (checked && mode === 'ask' && context) setMode('viewing')
  }

  const toggleMic = () => {
    setVoiceNote(null)
    if (listening) {
      recognitionRef.current?.stop()
      setListening(false)
      return
    }
    const Ctor = getSpeechRecognitionCtor()
    if (!Ctor) {
      setVoiceNote('Voice input is unavailable in this browser runtime.')
      return
    }
    try {
      const recognition = new Ctor()
      recognition.lang = 'en-US'
      recognition.interimResults = false
      recognition.continuous = false
      recognition.onresult = (event) => {
        const parts: string[] = []
        for (let i = 0; i < event.results.length; i++) {
          const transcript = event.results[i]?.[0]?.transcript?.trim()
          if (transcript) parts.push(transcript)
        }
        if (parts.length > 0) {
          const joined = parts.join(' ')
          setDraft(draft ? `${draft.trimEnd()} ${joined}` : joined)
          inputRef.current?.focus()
        }
      }
      recognition.onerror = () => {
        setListening(false)
        setVoiceNote('Could not capture audio. Check microphone permission.')
      }
      recognition.onend = () => setListening(false)
      recognitionRef.current = recognition
      setListening(true)
      recognition.start()
    } catch {
      setListening(false)
      setVoiceNote('Voice input could not start.')
    }
  }

  const handleFilesSelected = (files: FileList | null) => {
    if (!files || files.length === 0) return
    const next = Array.from(files)
    setAttachments((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`))
      return [...prev, ...next.filter((f) => !seen.has(`${f.name}:${f.size}`))]
    })
  }

  const handleDragOver = (event: DragEvent<HTMLFormElement>) => {
    if (!event.dataTransfer?.types?.includes('Files')) return
    event.preventDefault()
    if (!draggingFile) setDraggingFile(true)
  }

  const handleDragLeave = (event: DragEvent<HTMLFormElement>) => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setDraggingFile(false)
    }
  }

  const handleDrop = (event: DragEvent<HTMLFormElement>) => {
    if (!event.dataTransfer?.files?.length) return
    event.preventDefault()
    setDraggingFile(false)
    handleFilesSelected(event.dataTransfer.files)
    inputRef.current?.focus()
  }

  const submit = async () => {
    if (empty) return
    const rawText = draft
    const attachedNames = attachments.map((f) => f.name)
    const payload =
      attachedNames.length > 0
        ? `${rawText.trim()}${rawText.trim() ? '\n\n' : ''}[Attached files: ${attachedNames.join(', ')}]`
        : rawText

    setFailed(false)
    setVoiceNote(null)
    onActiveChange(false)
    if (launchTimerRef.current) clearTimeout(launchTimerRef.current)
    if (handoffTimerRef.current) clearTimeout(handoffTimerRef.current)
    setLaunchedPrompt(rawText.trim() || attachedNames.join(', '))
    setLaunchPhase(pending ? 'queued' : 'creating')

    try {
      // The Home composer always starts a fresh conversation when idle; while a turn is running it queues.
      if (!pending) await newConversation()
      open()
      setDraft('')
      setAttachments([])
      if (pending) {
        enqueue(payload)
        setSentCount((c) => c + 1)
        launchTimerRef.current = setTimeout(() => setLaunchPhase(null), 1150)
        return
      }
      if (await send(payload)) {
        setSentCount((c) => c + 1)
        handoffTimerRef.current = setTimeout(() => setLaunchPhase('handoff'), 380)
        launchTimerRef.current = setTimeout(() => setLaunchPhase(null), 1550)
        return
      }
    } catch {
      // Falls through: the text goes back and the row says it was not sent.
    }
    setLaunchPhase(null)
    setLaunchedPrompt('')
    setDraft(rawText)
    setFailed(true)
  }

  const draftTokens = Math.max(0, Math.ceil((draft.trim().length + attachments.reduce((s, f) => s + f.name.length * 4, 0)) / 4))
  const contextOverhead = contextAware && context ? 1_450 : 320
  const thinkingOverhead = thinking === 'deep' ? 4_000 : thinking === 'standard' ? 1_200 : 0
  const estimatedTotalTokens = draftTokens + contextOverhead + thinkingOverhead + sentCount * 850
  const usagePct = Math.min(100, Math.max(1, Math.round((estimatedTotalTokens / selectedModel.contextWindow) * 100)))

  const placeholder =
    effectiveMode === 'create'
      ? 'Describe the new environment to create (location, buildings, PV, BESS)…'
      : effectiveMode === 'ask'
        ? 'Ask anything about energy dispatch, forecasting, or flexibility…'
        : run
          ? `Ask the agent about EXP-${run.id}`
          : 'Ask the agent'

  return (
    <div ref={wrapperRef} className="relative z-30 w-full max-w-2xl">
      <form
        ref={formRef}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={`relative flex w-full flex-col overflow-hidden border bg-(--surface-bg) shadow-none transition-[border-color,border-radius] duration-150 ${
          active ? 'rounded-t-2xl rounded-b-none border-b-0' : 'rounded-2xl'
        } ${
          draggingFile
            ? 'border-dashed border-(--accent-background-strong) bg-(--interactive-selected-bg)'
            : active || launchPhase
              ? 'border-(--accent-background-strong)'
              : 'border-(--border-default)'
        }`}
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        {/* Top GPU hairline sweep animation when launching a new conversation & run */}
        <AnimatePresence>
          {launchPhase ? (
            <motion.div
              key="launch-sweep"
              aria-hidden="true"
              initial={reduceMotion ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2, ease: EASE_EXPO }}
              className="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden bg-(--interactive-selected-bg)"
            >
              {launchPhase === 'handoff' ? (
                <motion.div
                  initial={reduceMotion ? false : { scaleX: 0.4, originX: 0 }}
                  animate={{ scaleX: 1 }}
                  transition={{ duration: 0.26, ease: EASE_EXPO }}
                  className="h-full w-full bg-(--interactive-primary-bg)"
                />
              ) : (
                <div className="animate-composer-sweep h-full w-2/5 rounded-full bg-(--interactive-primary-bg)" />
              )}
            </motion.div>
          ) : null}
        </AnimatePresence>

        {/* ── ZONE 1: Top Context & Engine Strip ─────────────────────────────────── */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-2.5 pt-2 pb-1">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5" aria-live="polite">
            {failed ? (
              <Text as="p" variant="caption" tone="danger" role="alert" truncate className="px-1">
                Not sent. Your message is still here.
              </Text>
            ) : pending ? (
              <Text as="p" variant="caption" truncate className="px-1">
                The agent is working. Sent messages queue.
              </Text>
            ) : (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="bare"
                    size="bare"
                    aria-label="Prompt scope and mode"
                    className={`inline-flex h-6 max-w-full items-center gap-1.5 rounded-full border px-2.5 text-xs transition-colors duration-150 ${
                      effectiveMode === 'create'
                        ? 'border-(--interactive-selected-border) bg-(--interactive-selected-bg) font-medium text-(--accent-text)'
                        : 'border-(--border-subtle) bg-(--surface-subtle) text-(--text-muted) hover:border-(--border-default) hover:text-(--text-default)'
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`size-1.5 shrink-0 rounded-full ${
                        effectiveMode === 'create' || (contextAware && context)
                          ? 'bg-(--interactive-primary-bg)'
                          : 'bg-(--text-muted)'
                      }`}
                    />
                    <span className="truncate">
                      {effectiveMode === 'create' ? (
                        'Create new environment'
                      ) : effectiveMode === 'ask' ? (
                        <span className="text-(--text-soft)">Ask anything</span>
                      ) : context ? (
                        <>
                          Viewing <span className="font-medium text-(--text-default)">{context}</span>
                        </>
                      ) : (
                        'No run in view'
                      )}
                    </span>
                    <ChevronDown aria-hidden="true" className="size-3 shrink-0 opacity-70" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" sideOffset={6} className="w-72 shadow-none">
                  <DropdownMenuLabel>Prompt scope</DropdownMenuLabel>
                  {context ? (
                    <DropdownMenuItem onSelect={() => selectMode('viewing')} className="justify-between gap-2">
                      <span className="flex min-w-0 items-center gap-2">
                        <Sparkles className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                        <span className="truncate">Viewing {context}</span>
                      </span>
                      {effectiveMode === 'viewing' ? <Check className="size-3.5 text-(--accent-text)" aria-hidden="true" /> : null}
                    </DropdownMenuItem>
                  ) : null}
                  <DropdownMenuItem onSelect={() => selectMode('ask')} className="justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <Globe className="size-3.5" aria-hidden="true" />
                      <span>Ask anything</span>
                    </span>
                    {effectiveMode === 'ask' ? <Check className="size-3.5 text-(--accent-text)" aria-hidden="true" /> : null}
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => selectMode('create')} className="justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <Plus className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                      <span className="font-medium text-(--accent-text)">Create new environment</span>
                    </span>
                    {effectiveMode === 'create' ? <Check className="size-3.5 text-(--accent-text)" aria-hidden="true" /> : null}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onSelect={(event) => {
                      event.preventDefault()
                      toggleContextAware(!contextAware)
                    }}
                    className="justify-between gap-2"
                  >
                    <span className="flex flex-col">
                      <span className="text-xs font-medium text-(--text-default)">Context aware</span>
                      <span className="text-[11px] text-(--text-muted)">Share current site & run metrics</span>
                    </span>
                    <Switch checked={contextAware} onCheckedChange={toggleContextAware} aria-label="Context aware" />
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            )}

            {/* Tangible removable context/file chips right beside the scope pill */}
            {attachments.map((file) => (
              <span
                key={`${file.name}:${file.size}`}
                className="inline-flex h-6 items-center gap-1 rounded-full border border-(--border-default) bg-(--surface-bg) px-2 text-xs text-(--text-default)"
              >
                <FileText className="size-3 text-(--accent-text)" aria-hidden="true" />
                <span className="max-w-28 truncate font-medium">{file.name}</span>
                <span className="text-[10px] tabular-nums text-(--text-muted)">{formatBytes(file.size)}</span>
                <button
                  type="button"
                  aria-label={`Remove attachment ${file.name}`}
                  onClick={() => setAttachments((prev) => prev.filter((f) => !(f.name === file.name && f.size === file.size)))}
                  className="ml-0.5 rounded-full text-(--text-muted) transition-colors hover:text-(--text-default)"
                >
                  <X className="size-3" aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>

          {/* Model & Thinking selector pill anchored in top-right perimeter */}
          <Popover>
            <PopoverTrigger asChild>
              <Button
                type="button"
                variant="bare"
                size="bare"
                aria-label="Model and thinking settings"
                title={`${selectedModel.label} · Thinking: ${thinking}`}
                className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border border-(--border-subtle) bg-(--surface-subtle) px-2.5 text-xs font-medium text-(--text-soft) transition-colors duration-150 hover:border-(--border-default) hover:text-(--text-default)"
              >
                <Brain
                  aria-hidden="true"
                  className={`size-3 ${thinking !== 'off' ? 'text-(--accent-text)' : 'text-(--text-muted)'}`}
                />
                <span>{selectedModel.shortLabel}</span>
                {thinking !== 'off' ? (
                  <span className="hidden text-[10px] font-normal capitalize text-(--accent-text) sm:inline">
                    · {thinking}
                  </span>
                ) : null}
                <ChevronDown aria-hidden="true" className="size-3 text-(--text-muted)" />
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" sideOffset={6} className="w-72 p-3 shadow-none">
              <div className="flex flex-col gap-3">
                <div className="flex flex-col gap-1.5">
                  <Text as="p" variant="caption" weight="medium">
                    Model
                  </Text>
                  <div className="flex flex-col gap-1">
                    {AGENT_MODELS.map((model) => {
                      const selected = model.id === modelId
                      return (
                        <Button
                          key={model.id}
                          type="button"
                          variant="bare"
                          size="bare"
                          onClick={() => setModelId(model.id)}
                          className={`flex h-auto w-full items-center justify-between rounded-md border px-2.5 py-1.5 text-left transition-colors duration-150 ${
                            selected
                              ? 'border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)'
                              : 'border-transparent text-(--text-default) hover:bg-(--surface-subtle)'
                          }`}
                        >
                          <span className="flex flex-col">
                            <span className="text-xs font-medium">{model.label}</span>
                            <span className="text-[11px] text-(--text-muted)">{model.note}</span>
                          </span>
                          {selected ? <Check className="size-3.5 shrink-0" aria-hidden="true" /> : null}
                        </Button>
                      )
                    })}
                  </div>
                </div>

                <div className="flex flex-col gap-1.5 border-t border-(--border-subtle) pt-2.5">
                  <div className="flex items-center justify-between">
                    <Text as="p" variant="caption" weight="medium">
                      Thinking mode
                    </Text>
                    <span className="text-[11px] text-(--text-muted)">
                      {THINKING_MODES.find((t) => t.id === thinking)?.hint}
                    </span>
                  </div>
                  <div
                    role="group"
                    aria-label="Thinking mode"
                    className="grid grid-cols-3 gap-1 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-0.5"
                  >
                    {THINKING_MODES.map((item) => (
                      <Button
                        key={item.id}
                        type="button"
                        variant="bare"
                        size="bare"
                        aria-pressed={thinking === item.id}
                        onClick={() => setThinking(item.id)}
                        className={`h-6 rounded-md text-xs font-medium transition-colors duration-150 ${
                          thinking === item.id
                            ? 'border border-(--interactive-selected-border) bg-(--surface-bg) text-(--accent-text)'
                            : 'border border-transparent text-(--text-muted) hover:text-(--text-default)'
                        }`}
                      >
                        {item.label}
                      </Button>
                    ))}
                  </div>
                </div>

                <div className="flex items-center justify-between gap-3 border-t border-(--border-subtle) pt-2.5">
                  <div className="flex flex-col">
                    <Text as="span" size="xs" weight="medium">
                      Context aware
                    </Text>
                    <Text as="span" variant="caption">
                      Attach active site & run data
                    </Text>
                  </div>
                  <Switch checked={contextAware} onCheckedChange={toggleContextAware} aria-label="Toggle context awareness" />
                </div>
              </div>
            </PopoverContent>
          </Popover>
        </div>

        {/* ── ZONE 2: Primary Prompt Canvas ──────────────────────────────────────── */}
        <div className="px-3 py-1">
          <Textarea
            ref={inputRef}
            rows={1}
            aria-label="Ask the AI agent"
            placeholder={placeholder}
            value={draft}
            onFocus={() => onActiveChange(true)}
            onClick={() => onActiveChange(true)}
            onChange={(event) => {
              setFailed(false)
              setVoiceNote(null)
              setDraft(event.target.value)
            }}
            onCompositionStart={() => {
              composingRef.current = true
            }}
            onCompositionEnd={() => {
              setTimeout(() => {
                composingRef.current = false
              }, 0)
            }}
            onKeyDown={(event) => {
              const { key, shiftKey, nativeEvent } = event
              if (shouldSubmitOnEnter({ key, shiftKey, isComposing: nativeEvent.isComposing, keyCode: nativeEvent.keyCode }, composingRef.current)) {
                event.preventDefault()
                formRef.current?.requestSubmit()
              } else if (key === 'Escape') {
                if (active) onActiveChange(false)
                else if (draft.length === 0) event.currentTarget.blur()
              }
            }}
            className="max-h-36 min-h-8 w-full resize-none overflow-y-auto rounded-none border-0 bg-transparent px-0.5 py-1 text-sm leading-6 shadow-none focus-visible:border-0 focus-visible:ring-0"
          />

          {/* Choreographed inline create-conversation & handoff animation strip */}
          <AnimatePresence initial={false}>
            {launchPhase ? (
              <motion.div
                key="launch-card"
                role="status"
                aria-live="polite"
                initial={reduceMotion ? false : { opacity: 0, height: 0, y: 6 }}
                animate={{ opacity: 1, height: 'auto', y: 0 }}
                exit={reduceMotion ? { opacity: 0 } : { opacity: 0, height: 0, x: 14 }}
                transition={{ duration: 0.24, ease: EASE_EXPO }}
                className="overflow-hidden"
              >
                <div className="mt-1.5 mb-0.5 flex flex-col gap-1.5 rounded-xl border border-(--interactive-selected-border) bg-(--interactive-selected-bg) px-3 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <motion.span
                        key={launchPhase}
                        initial={reduceMotion ? false : { scale: 0.7, opacity: 0 }}
                        animate={{ scale: 1, opacity: 1 }}
                        transition={{ duration: 0.2, ease: EASE_EXPO }}
                        className="flex size-5 shrink-0 items-center justify-center rounded-full bg-(--interactive-primary-bg) text-(--interactive-primary-text)"
                      >
                        {launchPhase === 'handoff' ? (
                          <Check className="size-3 stroke-[2.5]" aria-hidden="true" />
                        ) : (
                          <Spinner size="sm" className="size-3 text-(--interactive-primary-text)" />
                        )}
                      </motion.span>
                      <span className="truncate text-xs font-medium text-(--accent-text)">
                        {launchPhase === 'creating'
                          ? 'Creating new conversation…'
                          : launchPhase === 'queued'
                            ? 'Queued for active conversation'
                            : 'Conversation created — running in Agent'}
                      </span>
                    </div>
                    <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-(--accent-text)">
                      <span>{launchPhase === 'handoff' ? 'Opened' : selectedModel.shortLabel}</span>
                      <ArrowRight
                        aria-hidden="true"
                        className={`size-3 ${launchPhase === 'handoff' ? 'animate-composer-handoff' : ''}`}
                      />
                    </span>
                  </div>

                  {launchedPrompt ? (
                    <div className="flex items-center justify-between gap-2 rounded-lg border border-(--interactive-selected-border) bg-(--surface-bg)/85 px-2.5 py-1 text-[11px] text-(--text-soft)">
                      <span className="truncate">“{launchedPrompt}”</span>
                      <div className="flex shrink-0 items-center gap-1.5 text-[10px] font-medium">
                        <span className="inline-flex items-center gap-1 text-(--accent-text)">
                          <Check className="size-2.5" aria-hidden="true" />
                          Thread
                        </span>
                        <span aria-hidden="true" className="text-(--text-muted)">·</span>
                        <span className={launchPhase === 'handoff' ? 'inline-flex items-center gap-1 text-(--accent-text)' : 'text-(--text-muted)'}>
                          {launchPhase === 'handoff' ? <Check className="size-2.5" aria-hidden="true" /> : null}
                          Run
                        </span>
                      </div>
                    </div>
                  ) : null}
                </div>
              </motion.div>
            ) : listening || voiceNote || draggingFile ? (
              <motion.div
                key="status-note"
                role="status"
                aria-live="polite"
                initial={reduceMotion ? false : { opacity: 0, height: 0, y: 4 }}
                animate={{ opacity: 1, height: 'auto', y: 0 }}
                exit={reduceMotion ? { opacity: 0 } : { opacity: 0, height: 0, y: -4 }}
                transition={{ duration: 0.18, ease: EASE_EXPO }}
                className="overflow-hidden"
              >
                <div className="mt-1 mb-0.5 flex items-center gap-2 rounded-lg border border-(--interactive-selected-border) bg-(--interactive-selected-bg) px-2.5 py-1.5 text-xs text-(--accent-text)">
                  {draggingFile ? (
                    <span className="font-medium">Drop files to attach to this prompt</span>
                  ) : listening ? (
                    <>
                      <span className="size-2 shrink-0 animate-pulse rounded-full bg-(--interactive-primary-bg)" aria-hidden="true" />
                      <span className="font-medium">Listening… speak your prompt</span>
                    </>
                  ) : (
                    <span className="text-(--text-soft)">{voiceNote}</span>
                  )}
                </div>
              </motion.div>
            ) : null}
          </AnimatePresence>
        </div>

        {/* Hidden file input for Attach */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".csv,.json,.txt,.md,.pdf,.xlsx,.png,.jpg,.jpeg"
          className="sr-only"
          aria-hidden="true"
          tabIndex={-1}
          onChange={(event) => {
            handleFilesSelected(event.target.files)
            event.target.value = ''
          }}
        />

        {/* ── ZONE 3: Bottom Perimeter Action Rail ───────────────────────────────── */}
        <div className="flex items-center justify-between gap-2 px-2.5 pt-0.5 pb-2">
          {/* Left: calm input-modifier tools */}
          <div className="flex items-center gap-0.5">
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label="Attach file"
              title="Attach CSV, JSON, PDF, or image"
              onClick={() => fileInputRef.current?.click()}
              className="size-7 rounded-lg text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
            >
              <Paperclip aria-hidden="true" className="size-3.5" />
            </Button>

            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label="Voice input"
              aria-pressed={listening}
              title={listening ? 'Stop listening' : 'Speak prompt'}
              onClick={toggleMic}
              className={`size-7 rounded-lg ${
                listening
                  ? 'border border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)'
                  : 'text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)'
              }`}
            >
              {listening ? <MicOff aria-hidden="true" className="size-3.5" /> : <Mic aria-hidden="true" className="size-3.5" />}
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Example prompts"
                  title="Example prompts"
                  className="size-7 rounded-lg text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                >
                  <Lightbulb aria-hidden="true" className="size-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="start"
                sideOffset={6}
                className="max-w-80 shadow-none"
                onCloseAutoFocus={(event) => {
                  event.preventDefault()
                  inputRef.current?.focus()
                }}
              >
                <DropdownMenuLabel>{run ? `EXP-${run.id} analysis` : 'Suggested prompts'}</DropdownMenuLabel>
                {prompts.map((prompt) => (
                  <DropdownMenuItem
                    key={prompt}
                    className="whitespace-normal py-1.5 leading-snug"
                    onSelect={() => {
                      setFailed(false)
                      setDraft(prompt)
                      onActiveChange(false)
                    }}
                  >
                    {prompt}
                  </DropdownMenuItem>
                ))}
                <DropdownMenuSeparator />
                <DropdownMenuLabel>Create new environment</DropdownMenuLabel>
                {CREATE_ENV_PRESETS.map((preset) => (
                  <DropdownMenuItem
                    key={preset.id}
                    className="whitespace-normal py-1.5 leading-snug"
                    onSelect={() => {
                      setFailed(false)
                      setMode('create')
                      setDraft(preset.prompt)
                      onActiveChange(false)
                    }}
                  >
                    {preset.title}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {/* Right: live Usage meter + primary Send anchor */}
          <div className="flex items-center gap-1.5">
            <Popover>
              <PopoverTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label="Usage check"
                  title="Check context & token usage"
                  className="h-7 gap-1 rounded-lg px-2 text-[11px] font-medium tabular-nums text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                >
                  <Gauge aria-hidden="true" className="size-3.5" />
                  <span>{usagePct}%</span>
                </Button>
              </PopoverTrigger>
              <PopoverContent align="end" sideOffset={6} className="w-64 p-3 shadow-none">
                <div className="flex flex-col gap-2.5">
                  <div className="flex items-center justify-between">
                    <Text as="p" size="xs" weight="semibold">
                      Usage check
                    </Text>
                    <Badge variant="brand" size="xs">
                      {usagePct}% window
                    </Badge>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-(--surface-subtle)">
                    <div
                      className="h-full rounded-full bg-(--interactive-primary-bg) transition-[width] duration-200"
                      style={{ width: `${usagePct}%` }}
                    />
                  </div>
                  <dl className="grid grid-cols-[1fr_auto] gap-y-1.5 border-t border-(--border-subtle) pt-2 text-xs">
                    <dt className="text-(--text-muted)">Model</dt>
                    <dd className="font-medium text-(--text-default)">{selectedModel.shortLabel}</dd>
                    <dt className="text-(--text-muted)">Thinking</dt>
                    <dd className="font-medium capitalize text-(--text-default)">{thinking}</dd>
                    <dt className="text-(--text-muted)">Context aware</dt>
                    <dd className="font-medium text-(--accent-text)">{contextAware ? 'On' : 'Off'}</dd>
                    <dt className="text-(--text-muted)">Draft estimate</dt>
                    <dd className="font-medium tabular-nums text-(--text-default)">~{draftTokens} tok</dd>
                    <dt className="text-(--text-muted)">Session total</dt>
                    <dd className="font-medium tabular-nums text-(--text-default)">
                      {(estimatedTotalTokens / 1000).toFixed(1)}k / {Math.round(selectedModel.contextWindow / 1000)}k
                    </dd>
                  </dl>
                </div>
              </PopoverContent>
            </Popover>

            <Button
              type="submit"
              size="icon-sm"
              variant={launchPhase ? 'default' : empty || isOpen ? 'secondary' : 'default'}
              className="size-7 shrink-0 overflow-hidden rounded-lg"
              aria-label={pending ? 'Queue for the AI agent' : 'Send to the AI agent'}
              aria-keyshortcuts="Enter"
              title="Enter sends, Shift+Enter starts a new line"
              disabled={empty && !launchPhase}
            >
              <AnimatePresence mode="wait" initial={false}>
                {launchPhase === 'creating' ? (
                  <motion.span
                    key="btn-spin"
                    initial={reduceMotion ? false : { scale: 0.6, opacity: 0 }}
                    animate={{ scale: 1, opacity: 1 }}
                    exit={{ scale: 0.6, opacity: 0 }}
                    transition={{ duration: 0.14, ease: EASE_EXPO }}
                    className="flex items-center justify-center"
                  >
                    <Spinner size="sm" className="size-3.5 text-(--interactive-primary-text)" />
                  </motion.span>
                ) : launchPhase === 'handoff' || launchPhase === 'queued' ? (
                  <motion.span
                    key="btn-check"
                    initial={reduceMotion ? false : { scale: 0.6, opacity: 0 }}
                    animate={{ scale: 1, opacity: 1 }}
                    exit={{ scale: 0.6, opacity: 0 }}
                    transition={{ duration: 0.16, ease: EASE_EXPO }}
                    className="flex items-center justify-center"
                  >
                    <Check aria-hidden="true" className="size-3.5 stroke-[2.5]" />
                  </motion.span>
                ) : (
                  <motion.span
                    key="btn-send"
                    initial={reduceMotion ? false : { scale: 0.8, opacity: 0 }}
                    animate={{ scale: 1, opacity: 1 }}
                    exit={{ scale: 0.8, opacity: 0 }}
                    transition={{ duration: 0.14, ease: EASE_EXPO }}
                    className="flex items-center justify-center"
                  >
                    <ArrowUp aria-hidden="true" className="size-3.5" />
                  </motion.span>
                )}
              </AnimatePresence>
            </Button>
          </div>
        </div>
      </form>

      {/* ── UNIFIED ATTACHED SUGGESTION DRAWER (zero gap, one Spotlight card) ──── */}
      <div
        role="region"
        aria-label="AI prompt options"
        aria-hidden={!active}
        inert={!active}
        className={`absolute inset-x-0 top-full z-30 rounded-b-2xl border border-t border-(--accent-background-strong) border-t-(--border-subtle) bg-(--surface-bg) p-3 shadow-none transition-[opacity,transform] duration-180 ease-[cubic-bezier(0.2,0,0,1)] will-change-[opacity,transform] motion-reduce:transition-none ${
          active ? 'translate-y-0 opacity-100' : 'pointer-events-none -translate-y-1 opacity-0'
        }`}
      >
        <div className="mb-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Text as="p" size="xs" weight="semibold">
              {effectiveMode === 'create'
                ? 'Create new environment with prompt'
                : effectiveMode === 'ask'
                  ? 'Ask anything'
                  : run
                    ? `Suggestions for EXP-${run.id}`
                    : 'Suggested prompts'}
            </Text>
            {effectiveMode === 'create' ? (
              <Badge variant="brand" size="xs">
                Prompt builder
              </Badge>
            ) : null}
          </div>
          {effectiveMode === 'create' ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => selectMode(context ? 'viewing' : 'ask')}
              className="h-6 px-2 text-xs text-(--text-muted) hover:text-(--text-default)"
            >
              Back to {run ? `EXP-${run.id}` : 'general'}
            </Button>
          ) : (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => selectMode('create')}
              className="h-6 gap-1 px-2 text-xs font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
            >
              <Plus className="size-3" aria-hidden="true" />
              Create new environment
              <ArrowRight className="size-3" aria-hidden="true" />
            </Button>
          )}
        </div>

        {effectiveMode === 'create' ? (
          <div className="grid gap-2 sm:grid-cols-2">
            {CREATE_ENV_PRESETS.map((preset) => {
              const Icon = preset.icon
              return (
                <Button
                  key={preset.id}
                  type="button"
                  variant="bare"
                  size="bare"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => pickPrompt(preset.prompt)}
                  className="group flex h-auto items-start justify-start gap-2.5 rounded-xl border border-(--border-subtle) bg-(--surface-subtle) p-2.5 text-left transition-colors duration-150 hover:border-(--interactive-selected-border) hover:bg-(--interactive-selected-bg)"
                >
                  <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg border border-(--interactive-selected-border) bg-(--surface-bg) text-(--accent-text)">
                    <Icon className="size-3.5" aria-hidden="true" />
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="truncate text-xs font-medium text-(--text-default)">{preset.title}</span>
                    <span className="truncate text-[11px] text-(--text-muted)">{preset.subtitle}</span>
                    {preset.tags ? (
                      <span className="mt-0.5 inline-flex text-[10px] font-medium text-(--accent-text)">{preset.tags}</span>
                    ) : null}
                  </span>
                  <ArrowRight
                    aria-hidden="true"
                    className="mt-1 size-3.5 shrink-0 text-(--accent-text) opacity-0 transition-opacity duration-150 group-hover:opacity-100"
                  />
                </Button>
              )
            })}
          </div>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2">
            {analyzeCards.map((card) => {
              const Icon = card.icon
              return (
                <Button
                  key={card.id}
                  type="button"
                  variant="bare"
                  size="bare"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => pickPrompt(card.prompt)}
                  className="group flex h-auto items-start justify-start gap-2.5 rounded-xl border border-(--border-subtle) bg-(--surface-subtle) p-2.5 text-left transition-colors duration-150 hover:border-(--border-default) hover:bg-(--surface-bg)"
                >
                  <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg border border-(--border-default) bg-(--surface-bg) text-(--text-soft) transition-colors group-hover:border-(--interactive-selected-border) group-hover:text-(--accent-text)">
                    <Icon className="size-3.5" aria-hidden="true" />
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="truncate text-xs font-medium text-(--text-default)">{card.title}</span>
                    <span className="truncate text-[11px] text-(--text-muted)">{card.subtitle}</span>
                  </span>
                  <ArrowRight
                    aria-hidden="true"
                    className="mt-1 size-3.5 shrink-0 text-(--text-muted) opacity-0 transition-opacity duration-150 group-hover:opacity-100"
                  />
                </Button>
              )
            })}
          </div>
        )}

        {/* Quiet keyboard & context status footer */}
        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-(--border-subtle) pt-2 text-[11px] text-(--text-muted)">
          <span>
            {selectedModel.shortLabel} · Thinking: <strong className="font-medium capitalize text-(--text-soft)">{thinking}</strong> ·{' '}
            {contextAware ? 'Context aware' : 'No context'}
          </span>
          <span className="hidden items-center gap-2 sm:inline-flex">
            <span className="inline-flex items-center gap-1">
              <Kbd>
                <CornerDownLeft className="size-2.5" aria-hidden="true" />
              </Kbd>
              <span>Send</span>
            </span>
            <span className="inline-flex items-center gap-1">
              <Kbd>Esc</Kbd>
              <span>Close</span>
            </span>
          </span>
        </div>
      </div>
    </div>
  )
}
