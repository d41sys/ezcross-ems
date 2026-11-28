/**
 * Close Markdown that is cut off mid-stream so the partial text renders the way
 * the finished text will: `**MILP (HiGH` shows bold instead of literal asterisks
 * that turn bold a moment later. Applied only to the still-streaming tail; the
 * finished message renders its own text unchanged.
 */
export function healStreamingMarkdown(text: string): string {
  if (text.length === 0) return text

  // Unclosed code fence: close it so the rest is not parsed as prose.
  const fences = text.match(/^ {0,3}(```|~~~)/gm)?.length ?? 0
  if (fences % 2 === 1) return text.endsWith('\n') ? `${text}\`\`\`` : `${text}\n\`\`\``

  const cut = text.lastIndexOf('\n\n')
  const head = cut === -1 ? '' : text.slice(0, cut + 2)
  let tail = cut === -1 ? text : text.slice(cut + 2)

  // Half-typed link: show the label only until the URL is complete.
  tail = tail.replace(/\[([^\]\n]*)\]\([^)\s]*$/, '$1').replace(/\[([^\]\n]*)$/, '$1')

  // Inline code: an odd backtick count leaves a span open.
  const ticks = tail.match(/`/g)?.length ?? 0
  if (ticks % 2 === 1) return head + tail + '`'

  // Emphasis outside code spans. A dangling opener with nothing after it is dropped.
  const prose = tail.replace(/`[^`]*`/g, '')
  tail = tail.replace(/(\*\*|\*|__|_)\s*$/, match => (isOpener(prose, match.trim()) ? '' : match))
  const strong = countToken(tail.replace(/`[^`]*`/g, ''), '**')
  if (strong % 2 === 1) tail += '**'
  const em = countToken(tail.replace(/`[^`]*`/g, '').replace(/\*\*/g, '').replace(/^\s*\* /gm, ''), '*')
  if (em % 2 === 1) tail += '*'
  return head + tail
}

function countToken(text: string, token: string): number {
  let count = 0
  for (let i = text.indexOf(token); i !== -1; i = text.indexOf(token, i + token.length)) count++
  return count
}

/** True when `marker` at the end of `prose` opens emphasis (odd occurrence). */
function isOpener(prose: string, marker: string): boolean {
  if (marker === '') return false
  return countToken(prose, marker) % 2 === 1
}

/**
 * Private-use sentinel marking the caret position in streaming text. The
 * streaming renderer swaps it for the caret span; model text never keeps it.
 */
export const STREAM_CARET = '\uE000'

/**
 * Heals streaming `text` and appends {@link STREAM_CARET} after the last
 * visible character: inside an unclosed code fence the caret goes before the
 * synthetic closing fence so it lands in the code block.
 */
export function healWithStreamCaret(text: string): string {
  const clean = text.replaceAll(STREAM_CARET, '')
  const healed = healStreamingMarkdown(clean)
  if (healed.length > clean.length && healed.startsWith(clean) && /^\n?```$/.test(healed.slice(clean.length))) {
    return `${clean}${STREAM_CARET}\n\`\`\``
  }
  return healed + STREAM_CARET
}
