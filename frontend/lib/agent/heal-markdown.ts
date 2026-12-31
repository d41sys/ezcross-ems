/** Language of the code fence in which the agent writes interface instead of text. */
export const ANSWER_UI_FENCE = 'openui-lang'

/**
 * The part of a reply that is still being written which can be drawn now and keeps its shape when more
 * arrives. Applied only while the text streams; the finished message renders its own text unchanged.
 *
 * - `**MILP (HiGH` is closed, so it shows bold instead of asterisks that turn bold a moment later.
 * - A line that is only a marker so far (`-`, `2.`, `##`) waits for its first word.
 * - A table waits for its first complete row and then grows by whole rows, interface by whole statements.
 */
export function drawableMarkdown(text: string): string {
  let out = text.replace(/(^|\n)[ \t]*(?:[-*+#>]+|\d+[.)]?|[`~]{1,3}[\w-]*)[ \t]*$/, '$1')

  // Unclosed code fence: close it so the rest is not parsed as prose.
  const fences = [...out.matchAll(/^ {0,3}(?:```|~~~)(.*)$/gm)]
  if (fences.length % 2 === 1) {
    if (fences.at(-1)![1]!.trim() === ANSWER_UI_FENCE) out = out.slice(0, out.lastIndexOf('\n') + 1)
    return out.endsWith('\n') ? `${out}\`\`\`` : `${out}\n\`\`\``
  }

  out = out.replace(/(^|\n)([ \t]*\|[^\n]*(?:\n[ \t]*\|[^\n]*)*\n?)$/, (_, before: string, table: string) => {
    const rows = table.slice(0, table.lastIndexOf('\n') + 1)
    // Header, dashes and one row: less than that is not a table yet.
    return before + (rows.split('\n').length > 3 ? rows : '')
  })
  return closeInline(out)
}

/** Closes emphasis, code and links left open in the last paragraph. */
function closeInline(text: string): string {
  const cut = text.lastIndexOf('\n\n')
  const head = cut === -1 ? '' : text.slice(0, cut + 2)
  let tail = cut === -1 ? text : text.slice(cut + 2)

  // Half-typed link: show the label only until the URL is complete.
  tail = tail.replace(/\[([^\]\n]*)\]\([^)\s]*$/, '$1').replace(/\[([^\]\n]*)$/, '$1')

  // Inline code: an odd backtick count leaves a span open.
  const ticks = tail.match(/`/g)?.length ?? 0
  if (ticks % 2 === 1) return `${head}${tail.trimEnd()}\``

  // Emphasis outside code spans. A dangling opener with nothing after it is dropped.
  const prose = tail.replace(/`[^`]*`/g, '')
  tail = tail.replace(/(\*\*|\*|__|_)\s*$/, match => (isOpener(prose, match.trim()) ? '' : match))
  const strong = countToken(tail.replace(/`[^`]*`/g, ''), '**')
  // A closing marker after a space does not close, so it goes in front of the space.
  if (strong % 2 === 1) tail = `${tail.trimEnd()}**`
  const em = countToken(tail.replace(/`[^`]*`/g, '').replace(/\*\*/g, '').replace(/^\s*\* /gm, ''), '*')
  if (em % 2 === 1) tail = `${tail.trimEnd()}*`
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
