import * as React from 'react'

/** Fades the top/bottom edge of a vertical scroll container while there is more to scroll to. */
export function useScrollFade<T extends HTMLElement>() {
  const ref = React.useRef<T>(null)
  const [fade, setFade] = React.useState<{ top: boolean; bottom: boolean }>({ top: false, bottom: false })

  const update = React.useCallback(() => {
    const el = ref.current
    if (!el) return
    const top = el.scrollTop > 4
    const bottom = el.scrollTop + el.clientHeight < el.scrollHeight - 4
    setFade((prev) => (prev.top === top && prev.bottom === bottom ? prev : { top, bottom }))
  }, [])

  React.useEffect(() => {
    const el = ref.current
    if (!el) return
    update()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(update)
    observer.observe(el)
    if (el.firstElementChild) observer.observe(el.firstElementChild)
    return () => observer.disconnect()
  }, [update])

  const className =
    fade.top && fade.bottom
      ? '[mask-image:linear-gradient(to_bottom,transparent,black_20px,black_calc(100%-20px),transparent)]'
      : fade.top
        ? '[mask-image:linear-gradient(to_bottom,transparent,black_20px,black)]'
        : fade.bottom
          ? '[mask-image:linear-gradient(to_bottom,black,black_calc(100%-20px),transparent)]'
          : ''

  return { ref, onScroll: update, className }
}
