import { useCallback, useEffect, useState } from 'react'

/** Copies text; `copied` stays true for a moment afterwards, for the tick on the button. */
export function useCopy(): { copied: boolean; copy: (text: string) => Promise<void> } {
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), 1500)
    return () => window.clearTimeout(timer)
  }, [copied])

  const copy = useCallback(async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
    } catch {
      // Sandboxed or insecure contexts: fall back to a transient textarea selection.
      const textArea = document.createElement('textarea')
      textArea.value = text
      document.body.appendChild(textArea)
      textArea.select()
      try {
        if (document.execCommand('copy')) setCopied(true)
      } finally {
        document.body.removeChild(textArea)
      }
    }
  }, [])

  return { copied, copy }
}
