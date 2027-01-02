'use client'

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'

import { AGENT_PROMPT_SUGGESTIONS } from '@/components/agent/agent-composer'
import { AgentModelPicker } from '@/components/agent/agent-model-picker'
import { useAgent } from '@/components/agent/agent-provider'
import {
  ArrowRightWorkbenchIcon,
  ArrowUpWorkbenchIcon,
  Badge,
  BuildingEnvIcon,
  Button,
  CommunityEnvIcon,
  CompareRunsIcon,
  CustomPromptEnvIcon,
  DispatchWaveIcon,
  DriversChartIcon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  ExamplesIdeaIcon,
  Kbd,
  MaximizeWorkbenchIcon,
  MicOffIcon,
  MicOnIcon,
  MicrogridEnvIcon,
  PeakBatteryIcon,
  PlusWorkbenchIcon,
  Text,
  Textarea,
  type WorkbenchIcon,
} from '@/components/ui'
import type { Experiment } from '@/lib/api'
import { shouldSubmitOnEnter } from '@/lib/agent/composer'

interface PromptCard {
  id: string
  title: string
  subtitle: string
  tags?: string
  icon: WorkbenchIcon
  prompt: string
}

const CREATE_ENV_PRESETS: readonly PromptCard[] = [
  {
    id: 'lec',
    title: 'Residential energy community',
    subtitle: '4 homes, rooftop PV, EV & 100 kWh BESS',
    tags: 'LEC · PV · BESS · EV',
    icon: CommunityEnvIcon,
    prompt: 'Create a new LEC environment in Eindhoven with 4 residential buildings, rooftop PV, EV chargers, and a shared 100 kWh battery',
  },
  {
    id: 'office',
    title: 'Commercial office building',
    subtitle: '50 kWp PV, 120 kWh BESS & heat pump',
    tags: 'Building · PV · HP',
    icon: BuildingEnvIcon,
    prompt: 'Create a new building environment in NL for an office with 50 kWp solar PV, a 120 kWh battery, and a heat pump',
  },
  {
    id: 'microgrid',
    title: 'Industrial microgrid',
    subtitle: '200 kWp PV & 500 kWh peak shaving',
    tags: 'Grid · Peak shaving',
    icon: MicrogridEnvIcon,
    prompt: 'Create a new grid network environment in NL with industrial load, 200 kWp PV, and a 500 kWh peak-shaving battery',
  },
  {
    id: 'custom',
    title: 'Custom environment from prompt',
    subtitle: 'Custom site, assets & tariffs',
    tags: 'Custom prompt',
    icon: CustomPromptEnvIcon,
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

export interface HomeComposerProps {
  run: Experiment | undefined
  siteName?: string
  active: boolean
  onActiveChange: (active: boolean) => void
}

/**
 * Home AI composer — 3-zone Spotlight architecture:
 *  1. Status strip: what happened to the last message on the left, the agent's model picker on the right.
 *  2. Breathable auto-expanding prompt canvas.
 *  3. Perimeter action rail: Mic, Examples on the left; Send anchor on the right.
 *  Submitting shifts layout attention directly into the Full-View AI Agent chat panel with live Model Reasoning.
 *  When docked in Split side-panel mode, collapses into a quiet 1-line strip so attention stays on the right panel.
 */
const COMPOSER_EASE = [0.16, 1, 0.3, 1] as const

export function HomeComposer({ run, siteName, active, onActiveChange }: HomeComposerProps) {
  const { draft, setDraft, open, openFullView, isOpen, fullView, send, pending, enqueue, newConversation } = useAgent()
  const reduceMotion = useReducedMotion()
  const wrapperRef = useRef<HTMLDivElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  // WebKit fires the confirming Enter keydown after `compositionend`; the reset waits a tick.
  const composingRef = useRef(false)

  /** The suggestion panel shows the prompts that create an environment. */
  const [creating, setCreating] = useState(false)
  const [listening, setListening] = useState(false)
  const [voiceNote, setVoiceNote] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)

  const empty = !draft.trim()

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
        icon: DispatchWaveIcon,
        prompt: text,
      }))
    }
    return [
      {
        id: 'explain',
        title: 'Explain dispatch',
        subtitle: `Hourly battery & grid schedule of EXP-${run.id}`,
        icon: DispatchWaveIcon,
        prompt: `Explain the dispatch of EXP-${run.id}`,
      },
      {
        id: 'drivers',
        title: 'Cost & margin drivers',
        subtitle: `What drove the result of EXP-${run.id}?`,
        icon: DriversChartIcon,
        prompt: `What drove the result of EXP-${run.id}?`,
      },
      {
        id: 'compare',
        title: 'Compare runs',
        subtitle: `Benchmark EXP-${run.id} against other runs`,
        icon: CompareRunsIcon,
        prompt: `Compare EXP-${run.id} with my other runs`,
      },
      {
        id: 'peaks',
        title: 'Peak & battery savings',
        subtitle: siteName ? `Find further savings for ${siteName}` : `Find peak shaving opportunities in EXP-${run.id}`,
        icon: PeakBatteryIcon,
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

  const showCreatePrompts = () => {
    setCreating(true)
    requestAnimationFrame(() => inputRef.current?.focus())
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

  const submit = async () => {
    if (empty) return
    const rawText = draft
    setFailed(false)
    setVoiceNote(null)
    onActiveChange(false)

    try {
      // Shift attention straight into the Full-View AI Agent chat panel on submit.
      if (!pending) await newConversation()
      if (openFullView) openFullView()
      else open()
      setDraft('')
      if (pending) {
        enqueue(rawText)
        return
      }
      if (await send(rawText)) return
    } catch {
      // Falls through: the text goes back and the row says it was not sent.
    }
    setDraft(rawText)
    setFailed(true)
  }

  const placeholder = creating
    ? 'Describe the new environment to create (location, buildings, PV, BESS)…'
    : run
      ? `Ask the agent about EXP-${run.id}`
      : 'Ask the agent'

  const docked = isOpen && !fullView

  return (
    <div ref={wrapperRef} className="relative z-30 w-full max-w-2xl">
      {docked ? (
        <div className="flex w-full items-center justify-between gap-3 rounded-xl border border-(--border-default) bg-(--surface-bg) px-3 py-2">
          <div className="flex min-w-0 items-center gap-2 text-xs text-(--text-soft)">
            <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-(--interactive-primary-bg) motion-safe:animate-pulse" />
            <span className="truncate">Conversation active in the Agent panel on the right</span>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {openFullView ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={openFullView}
                className="h-6 gap-1.5 rounded-md px-2 text-xs font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
              >
                <MaximizeWorkbenchIcon className="size-3.5" aria-hidden="true" />
                <span>Full view</span>
              </Button>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="relative w-full">
          <form
            ref={formRef}
            className={`relative flex w-full flex-col overflow-hidden rounded-2xl border bg-(--surface-bg) shadow-none transition-[border-color,background-color] duration-150 ${
              active ? 'border-(--accent-background-strong)' : 'border-(--border-default)'
            }`}
            onSubmit={(event) => {
              event.preventDefault()
              void submit()
            }}
          >

        {/* ── ZONE 1: Status & Engine Strip ─────────────────────────────────── */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-2 pt-2 pb-1">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5" aria-live="polite">
            {failed ? (
              <Text as="p" variant="caption" tone="danger" role="alert" truncate className="px-1">
                Not sent. Your message is still here.
              </Text>
            ) : pending ? (
              <Text as="p" variant="caption" truncate className="px-1">
                The agent is working. Sent messages queue.
              </Text>
            ) : null}
          </div>

          <AgentModelPicker align="end" className="h-6 rounded-full border border-(--border-subtle) bg-(--surface-subtle) hover:border-(--border-default)" />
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

          {/* Inline status strip for voice listening */}
          {listening || voiceNote ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-1 mb-0.5 flex items-center gap-2 rounded-lg border border-(--interactive-selected-border) bg-(--interactive-selected-bg) px-2.5 py-1.5 text-xs text-(--accent-text)"
            >
              {listening ? (
                <>
                  <span className="size-2 shrink-0 motion-safe:animate-pulse rounded-full bg-(--interactive-primary-bg)" aria-hidden="true" />
                  <span className="font-medium">Listening… speak your prompt</span>
                </>
              ) : (
                <span className="text-(--text-soft)">{voiceNote}</span>
              )}
            </div>
          ) : null}
        </div>

        {/* ── ZONE 3: Bottom Perimeter Action Rail ───────────────────────────────── */}
        <div className="flex items-center justify-between gap-2 px-2 pt-0.5 pb-2">
          {/* Left: calm input-modifier tools */}
          <div className="flex items-center gap-0.5">
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label="Voice input"
              aria-pressed={listening}
              title={listening ? 'Stop listening' : 'Speak prompt'}
              onClick={toggleMic}
              className={`size-7 rounded-md ${
                listening
                  ? 'border border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)'
                  : 'text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)'
              }`}
            >
              {listening ? <MicOffIcon aria-hidden="true" className="size-4" /> : <MicOnIcon aria-hidden="true" className="size-4" />}
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Example prompts"
                  title="Example prompts"
                  className="size-7 rounded-md text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                >
                  <ExamplesIdeaIcon aria-hidden="true" className="size-4" />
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
                      setCreating(true)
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

          <Button
            type="submit"
            size="icon-sm"
            variant={empty || isOpen ? 'secondary' : 'default'}
            className="size-7 shrink-0 rounded-md"
            aria-label={pending ? 'Queue for the AI agent' : 'Send to the AI agent'}
            aria-keyshortcuts="Enter"
            title="Enter sends, Shift+Enter starts a new line"
            disabled={empty}
          >
            <ArrowUpWorkbenchIcon aria-hidden="true" className="size-3.5" />
          </Button>
        </div>
      </form>

      {/* ── FLOATING SUGGESTION PANEL (crisp single-unit reveal, zero corner snap or card stagger) ── */}
      <AnimatePresence initial={false}>
        {active ? (
          <motion.div
            key="suggestion-drawer"
            role="region"
            aria-label="AI prompt options"
            initial={reduceMotion ? false : { opacity: 0, scale: 0.985, y: -4 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.99, y: -3 }}
            transition={{ duration: 0.16, ease: COMPOSER_EASE }}
            style={{ transformOrigin: 'top center' }}
            className="absolute inset-x-0 top-full z-30 mt-1.5 rounded-2xl border border-(--border-default) bg-(--surface-bg) p-3 shadow-none will-change-[opacity,transform]"
          >
            <div className="mb-2.5 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Text as="p" size="xs" weight="semibold">
                  {creating
                    ? 'Create new environment with prompt'
                    : run
                      ? `Suggestions for EXP-${run.id}`
                      : 'Suggested prompts'}
                </Text>
                {creating ? (
                  <Badge variant="brand" size="xs">
                    Prompt builder
                  </Badge>
                ) : null}
              </div>
              {creating ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => setCreating(false)}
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
                  onClick={showCreatePrompts}
                  className="h-6 gap-1 px-2 text-xs font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
                >
                  <PlusWorkbenchIcon className="size-3" aria-hidden="true" />
                  Create new environment
                  <ArrowRightWorkbenchIcon className="size-3" aria-hidden="true" />
                </Button>
              )}
            </div>

            {creating ? (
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
                      className="group flex h-full w-full items-start justify-start gap-2.5 rounded-xl border border-(--border-subtle) bg-(--surface-subtle) p-2.5 text-left transition-colors duration-150 hover:border-(--interactive-selected-border) hover:bg-(--interactive-selected-bg)"
                    >
                      <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md border border-(--interactive-selected-border) bg-(--surface-bg) text-(--accent-text)">
                        <Icon className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="truncate text-xs font-medium text-(--text-default)">{preset.title}</span>
                        <span className="truncate text-[11px] text-(--text-muted)">{preset.subtitle}</span>
                        {preset.tags ? (
                          <span className="mt-0.5 inline-flex text-[11px] font-medium text-(--accent-text)">{preset.tags}</span>
                        ) : null}
                      </span>
                      <ArrowRightWorkbenchIcon
                        aria-hidden="true"
                        className="mt-1 size-3.5 shrink-0 text-(--accent-text) opacity-0 transition-[opacity,transform] duration-150 group-hover:translate-x-0.5 group-hover:opacity-100"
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
                      className="group flex h-full w-full items-start justify-start gap-2.5 rounded-xl border border-(--border-subtle) bg-(--surface-subtle) p-2.5 text-left transition-colors duration-150 hover:border-(--border-default) hover:bg-(--surface-bg)"
                    >
                      <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md border border-(--border-default) bg-(--surface-bg) text-(--text-soft) transition-colors group-hover:border-(--interactive-selected-border) group-hover:text-(--accent-text)">
                        <Icon className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="truncate text-xs font-medium text-(--text-default)">{card.title}</span>
                        <span className="truncate text-[11px] text-(--text-muted)">{card.subtitle}</span>
                      </span>
                      <ArrowRightWorkbenchIcon
                        aria-hidden="true"
                        className="mt-1 size-3.5 shrink-0 text-(--text-muted) opacity-0 transition-[opacity,transform] duration-150 group-hover:translate-x-0.5 group-hover:opacity-100"
                      />
                    </Button>
                  )
                })}
              </div>
            )}

            {/* Quiet keyboard footer */}
            <div className="mt-2.5 flex flex-wrap items-center justify-end gap-2 border-t border-(--border-subtle) pt-2 text-[11px] text-(--text-muted)">
              <span className="hidden items-center gap-2 sm:inline-flex">
                <span className="inline-flex items-center gap-1">
                  <Kbd>↵</Kbd>
                  <span>Send</span>
                </span>
                <span className="inline-flex items-center gap-1">
                  <Kbd>Esc</Kbd>
                  <span>Close</span>
                </span>
              </span>
            </div>
          </motion.div>
        ) : null}
      </AnimatePresence>
        </div>
      )}
    </div>
  )
}
