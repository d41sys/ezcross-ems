'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'

export interface TypeFxProps extends Omit<React.HTMLAttributes<HTMLSpanElement>, 'children'> {
  words: string | string[]
  /** ms per typed character (deleting runs twice as fast). */
  speed?: number
  /** ms before typing starts. */
  delay?: number
  /** ms a finished word stays on screen. */
  hold?: number
  /** Cycle through `words` forever; otherwise stop after the last word. */
  loop?: boolean
}

/**
 * Typewriter with a blinking caret. Screen readers get the full text once;
 * the animated characters are aria-hidden. Timers are cleared on unmount
 * and restarted when `words` change.
 */
function TypeFx({ words, speed = 55, delay = 0, hold = 1800, loop = true, className, ...props }: TypeFxProps) {
  const list = React.useMemo(() => (Array.isArray(words) ? words : [words]), [words])
  const key = list.join('\u0000')
  const [text, setText] = React.useState('')
  const [done, setDone] = React.useState(false)

  React.useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    const wait = (ms: number) => {
      const { promise, resolve } = Promise.withResolvers<void>()
      timer = window.setTimeout(resolve, ms)
      return promise
    }

    ;(async () => {
      await Promise.resolve()
      if (cancelled) return
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        setText(list[list.length - 1] ?? '')
        setDone(true)
        return
      }

      setDone(false)
      await wait(delay)
      for (let index = 0; !cancelled; index = (index + 1) % list.length) {
        const word = list[index]
        for (let i = 1; i <= word.length && !cancelled; i++) {
          setText(word.slice(0, i))
          await wait(speed)
        }
        const last = index === list.length - 1
        if (cancelled || (last && !loop) || list.length === 1) {
          if (!cancelled) setDone(true)
          return
        }
        await wait(hold)
        for (let i = word.length - 1; i >= 0 && !cancelled; i--) {
          setText(word.slice(0, i))
          await wait(speed / 2)
        }
        await wait(speed * 4)
      }
    })()

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
    // `key` captures word changes; list identity may change every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, speed, delay, hold, loop])

  return (
    <span data-fx="type" className={cn('inline-flex items-baseline', className)} {...props}>
      <Text as="span" className="sr-only">{list.join(', ')}</Text>
      <Text as="span" aria-hidden="true" className="whitespace-pre leading-inherit font-inherit">{text}</Text>
      {!done && (
        <span
          aria-hidden="true"
          className="ml-0.5 inline-block h-[1em] w-[0.08em] min-w-px translate-y-[0.12em] bg-current animate-[fx-caret_1s_steps(1,end)_infinite]"
        />
      )}
    </span>
  )
}

export { TypeFx }
