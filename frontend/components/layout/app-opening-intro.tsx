'use client'

import { useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { DigiresLogo } from './digires-logo'

/** Plays once per full page/app boot; client-side route navigation keeps this true so it never replays mid-session. */
let hasPlayedThisBoot = false

/** Reset helper for unit tests. */
export function resetOpeningIntroForTest() {
  hasPlayedThisBoot = false
}

const PRECISION_EASE = [0.16, 1, 0.3, 1] as const
const TRACE_EASE = [0.22, 1, 0.36, 1] as const

/**
 * Day-ahead EMS dispatch silhouette: morning ramp, midday PV dip, evening peak,
 * and brief battery discharge below the zero baseline (y = 22).
 */
const DISPATCH_CURVE_PATH =
  'M 2 22 C 14 22, 22 6, 36 6 C 48 6, 54 15, 68 15 C 82 15, 92 21, 108 21 C 122 21, 130 9, 144 9 C 156 9, 162 29, 176 29 C 188 29, 194 14, 206 14 C 214 14, 218 22, 226 22'

type IntroPhase = 'idle' | 'playing' | 'revealing' | 'done'

function shouldSkipIntro(): boolean {
  if (typeof window === 'undefined') return true
  if (hasPlayedThisBoot) return true
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return true
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return true
  return false
}

export interface AppOpeningIntroProps {
  /** Called with `true` while the intro covers the shell and `false` as it hands off into the workspace. */
  onActiveChange?: (active: boolean) => void
  /** Force playback (used in tests or explicit replay previews). */
  force?: boolean
}

/**
 * Precision workbench opening sequence (~1.05s):
 *  1. Brand emblem locks into place on the dotted workbench canvas with a hairline baseline rule.
 *  2. Wordmark ("ezcross · EMS") reveals crisply while an emerald dispatch curve traces across the rule.
 *  3. Overlay optically dissolves in sync with the underlying shell settling into focus, then unmounts.
 */
export function AppOpeningIntro({ onActiveChange, force = false }: AppOpeningIntroProps) {
  const reduceMotion = useReducedMotion()
  const [phase, setPhase] = useState<IntroPhase>('idle')

  useEffect(() => {
    if (!force && (shouldSkipIntro() || reduceMotion)) {
      return
    }

    // Start immediately on client mount (post-hydration) so SSR and client HTML match cleanly.
    // Mark `hasPlayedThisBoot` only once the animation reaches handoff so React Strict Mode's
    // double-invoke cleanup does not cancel playback on the second mount.
    const startTimer = window.setTimeout(() => {
      setPhase('playing')
      onActiveChange?.(true)
    }, 0)

    const revealTimer = window.setTimeout(() => {
      hasPlayedThisBoot = true
      setPhase('revealing')
      onActiveChange?.(false)
    }, 700)

    const doneTimer = window.setTimeout(() => {
      setPhase('done')
    }, 1060)

    let skipDoneTimer: number | undefined
    const skip = (event: KeyboardEvent) => {
      if (event.key === 'Escape' || event.key === ' ') {
        hasPlayedThisBoot = true
        window.clearTimeout(startTimer)
        window.clearTimeout(revealTimer)
        window.clearTimeout(doneTimer)
        setPhase('revealing')
        onActiveChange?.(false)
        skipDoneTimer = window.setTimeout(() => setPhase('done'), 220)
      }
    }
    window.addEventListener('keydown', skip)

    return () => {
      window.clearTimeout(startTimer)
      window.clearTimeout(revealTimer)
      window.clearTimeout(doneTimer)
      if (skipDoneTimer !== undefined) window.clearTimeout(skipDoneTimer)
      window.removeEventListener('keydown', skip)
      onActiveChange?.(false)
    }
  }, [force, reduceMotion, onActiveChange])

  if (phase === 'idle' || phase === 'done') return null

  const revealing = phase === 'revealing'

  return (
    <motion.div
      data-testid="app-opening-intro"
      aria-hidden="true"
      initial={{ opacity: 1 }}
      animate={{ opacity: revealing ? 0 : 1 }}
      transition={{ duration: 0.34, ease: PRECISION_EASE }}
      className="look-grid pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-(--surface-canvas) select-none"
    >
      <motion.div
        initial={{ opacity: 1, scale: 1 }}
        animate={{ opacity: revealing ? 0 : 1, scale: revealing ? 0.965 : 1 }}
        transition={{ duration: 0.26, ease: PRECISION_EASE }}
        className="flex flex-col items-center gap-4"
      >
        {/* Top cluster: authentic DigiRES brand mark + crisp wordmark */}
        <div className="flex items-center gap-3">
          <motion.span
            initial={{ opacity: 0, scale: 0.88 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.24, ease: PRECISION_EASE }}
            className="flex size-10 items-center justify-center"
          >
            <DigiresLogo variant="mark" size={40} label={null} />
          </motion.span>

          <div className="overflow-hidden">
            <motion.div
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.28, delay: 0.08, ease: PRECISION_EASE }}
              className="flex items-baseline gap-2"
            >
              <span className="text-lg font-semibold tracking-[-0.02em] text-(--text-default)">
                ezcross
              </span>
              <span className="rounded-[5px] border border-(--border-default) bg-(--surface-bg) px-1.5 py-0.5 font-mono text-[10px] font-medium tracking-[0.06em] text-(--text-muted)">
                EMS
              </span>
            </motion.div>
          </div>
        </div>

        {/* Precision hairline dispatch trace */}
        <div className="relative flex w-[228px] flex-col items-center">
          <svg
            width="228"
            height="34"
            viewBox="0 0 228 34"
            fill="none"
            className="overflow-visible"
          >
            {/* Zero-kW architectural baseline rule */}
            <motion.line
              x1="0"
              y1="22"
              x2="228"
              y2="22"
              stroke="var(--border-default)"
              strokeWidth="1"
              initial={{ pathLength: 0, opacity: 0 }}
              animate={{ pathLength: 1, opacity: 1 }}
              transition={{ duration: 0.28, delay: 0.06, ease: PRECISION_EASE }}
            />
            {/* Day-ahead dispatch curve drawing smoothly left-to-right */}
            <motion.path
              d={DISPATCH_CURVE_PATH}
              stroke="var(--interactive-primary-bg)"
              strokeWidth="1.75"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={{ pathLength: 0, opacity: 0.25 }}
              animate={{ pathLength: 1, opacity: 1 }}
              transition={{ duration: 0.48, delay: 0.14, ease: TRACE_EASE }}
            />
            {/* Settled terminal node */}
            <motion.circle
              cx="226"
              cy="22"
              r="2.5"
              fill="var(--interactive-primary-bg)"
              initial={{ scale: 0, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ duration: 0.16, delay: 0.56, ease: PRECISION_EASE }}
            />
          </svg>
        </div>
      </motion.div>
    </motion.div>
  )
}
